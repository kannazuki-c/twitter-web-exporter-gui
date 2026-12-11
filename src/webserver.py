# -*- coding: utf-8 -*-
"""
Web 服务器模块
用于在局域网内提供推文浏览服务

这里只负责组装和生命周期：业务逻辑在 services/ 下，路由在 routes/ 下。
"""

import logging
import os
import secrets
import socket
import sys
import threading
from datetime import timedelta

from flask import Flask
from werkzeug.serving import make_server

from database import TweetDatabase
from routes import register_routes
from services.access_control import (  # noqa: F401（桌面端从这里导入）
    AccessControl, ACCOUNTS_CONFIG_KEY, ANONYMOUS_ROLE_CONFIG_KEY, encode_login_accounts,
    decode_login_accounts, load_anonymous_role, load_login_accounts, normalize_login_accounts,
    normalize_whitelist_ips
)
from services.backup_service import BackupService
from services.download_service import DownloadService
from services.integrity_service import IntegrityService
from services.jobs import JobManager
from services.media_index import MediaIndex, ProfileImageIndex
from services.media_probe import MediaProbe
from services.thumbnail_service import ThumbnailService
from services.export_service import ExportService
from services.tweet_presenter import TweetPresenter

logger = logging.getLogger(__name__)

# Web 服务器实例
_web_server = None
_server_thread = None
_is_running = False

# 由 Web /api/restart_app 触发的进程重启（后台服务启动时注册）
_restart_app_callback = None

# 后台服务的控制信息；不是由后台服务启动时（开发脚本、测试）为 None，控制接口不可用
_service_control = None


def set_service_control(control):
    global _service_control
    _service_control = control


def get_service_control():
    return _service_control


def set_restart_app_callback(callback):
    """注册进程重启回调；callback 无参数，在请求线程上调用，需要尽快返回。"""
    global _restart_app_callback
    _restart_app_callback = callback


def request_app_restart() -> bool:
    """请求重启主程序；未注册回调时返回 False"""
    if not _restart_app_callback:
        return False
    _restart_app_callback()
    return True


class WebServer:
    """组装 Flask 应用和各个服务"""

    def __init__(
        self,
        db: TweetDatabase,
        media_path: str,
        host: str = '0.0.0.0',
        port: int = 5001,
        deleted_db: TweetDatabase = None,
        allow_delete: bool = False,
        whitelist_enabled: bool = False,
        whitelist_ips: list[str] | None = None,
        login_enabled: bool = False,
        login_accounts: list[dict] | None = None
    ):
        """
        初始化 Web 服务器

        Args:
            db: 数据库实例
            media_path: 媒体文件路径
            host: 监听地址
            port: 监听端口
            deleted_db: 删除库实例，用于过滤已删除的推文
            allow_delete: 是否允许远程删除推文
            whitelist_enabled: 是否启用访问白名单
            whitelist_ips: 允许访问的 IP 列表
            login_enabled: 是否启用用户登录
            login_accounts: 登录账户列表
        """
        from app_config import load_config

        self.db = db
        self.deleted_db = deleted_db
        self.media_path = media_path
        self.host = host
        self.port = port
        self.allow_delete = allow_delete
        self._http_server = None

        self.jobs = JobManager()
        self.media_index = MediaIndex(media_path)
        # 头像目录在当前工作目录下
        self.profile_images = ProfileImageIndex(os.path.join(os.getcwd(), 'profile_images'))
        self.probe = MediaProbe()
        self.thumbnails = ThumbnailService(db, deleted_db, media_path, self.media_index, self.probe, self.jobs)
        self.integrity = IntegrityService(
            media_path, self.thumbnails.thumbnail_dir, self.media_index, self.probe, self.jobs
        )
        self.downloads = DownloadService(db, deleted_db, self.media_index, self.thumbnails, self.probe, self.jobs)
        self.backup = BackupService(self.jobs)
        self.presenter = TweetPresenter(db, self.media_index, self.thumbnails)
        self.exports = ExportService(db, deleted_db, self.media_index, self.downloads)

        self.access = AccessControl()
        self.access.configure(
            whitelist_enabled=whitelist_enabled,
            whitelist_ips=whitelist_ips,
            login_enabled=login_enabled,
            login_accounts=login_accounts,
            anonymous_role=load_anonymous_role(load_config())
        )

        # 获取 web 文件夹路径（兼容开发环境和 PyInstaller 打包后环境）
        base_path = sys._MEIPASS if getattr(sys, 'frozen', False) else os.path.dirname(__file__)
        self.app = Flask(
            __name__,
            template_folder=os.path.join(base_path, 'web'),
            static_folder=os.path.join(base_path, 'web', 'static')
        )
        self.app.config['SECRET_KEY'] = self._load_or_create_secret_key()
        self.app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=10)
        self.app.config['SESSION_COOKIE_HTTPONLY'] = True
        self.app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
        self.app.extensions['twegui'] = self
        register_routes(self.app)

        self.thumbnails.ensure_workers()

    @staticmethod
    def _load_or_create_secret_key() -> str:
        """读取会话签名密钥；不存在时随机生成并写入配置，重启后已登录会话仍然有效"""
        from app_config import load_config, update_config

        secret = load_config().get('webserver', 'session_secret_key', fallback='').strip()
        if len(secret) < 32:
            secret = secrets.token_hex(32)
            update_config({'webserver': {'session_secret_key': secret}})
        return secret

    def is_deleted(self, tweet_id: str) -> bool:
        """推文是否在删除库中"""
        return bool(self.deleted_db) and self.deleted_db.exists(tweet_id)

    def can_delete(self) -> bool:
        """当前请求者能否删除推文：开关打开，并且是管理员"""
        return self.allow_delete and self.access.is_admin()

    def get_local_ip(self) -> str:
        """获取本机局域网 IP 地址"""
        try:
            # 获取所有网络接口的 IP 地址
            hostname = socket.gethostname()
            all_ips = socket.gethostbyname_ex(hostname)[2]

            # 过滤出有效的局域网 IP
            valid_ips = []
            for ip in all_ips:
                # 排除 localhost
                if ip.startswith('127.'):
                    continue
                # 排除代理软件常用的 IP 段（如 Clash/Meta 的 198.18.x.x）
                if ip.startswith('198.18.'):
                    continue
                # 排除 APIPA 地址（169.254.x.x）
                if ip.startswith('169.254.'):
                    continue
                valid_ips.append(ip)

            if not valid_ips:
                # 如果没有找到有效 IP，回退到原来的方法
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.connect(('8.8.8.8', 80))
                ip = s.getsockname()[0]
                s.close()
                return ip

            # 优先选择常见的局域网 IP 段
            # 优先级：192.168.x.x > 10.x.x.x > 172.16-31.x.x > 其他
            for prefix in ['192.168.', '10.']:
                for ip in valid_ips:
                    if ip.startswith(prefix):
                        return ip

            # 检查 172.16.x.x - 172.31.x.x
            for ip in valid_ips:
                if ip.startswith('172.'):
                    parts = ip.split('.')
                    if len(parts) >= 2:
                        second_octet = int(parts[1])
                        if 16 <= second_octet <= 31:
                            return ip

            # 返回第一个有效 IP
            return valid_ips[0]

        except Exception:
            return '127.0.0.1'

    def bind(self):
        """创建 HTTP 服务器并绑定端口（同步执行，端口被占用等错误直接抛给调用方）"""
        # 禁用 Flask 的访问日志
        logging.getLogger('werkzeug').setLevel(logging.ERROR)

        # 修复 Windows 上 socket.getfqdn() 导致的启动慢问题
        # werkzeug 的 make_server 内部会调用 getfqdn() 进行 DNS 反向解析，
        # 在某些 Windows 网络配置下会耗时 10+ 秒
        # 解决方案：用 gethostname() 替换 getfqdn()，避免 DNS 查询
        _original_getfqdn = socket.getfqdn
        socket.getfqdn = lambda name='': socket.gethostname()

        try:
            # 使用 make_server 创建可关闭的服务器
            # werkzeug 绑定失败（端口被占用/无权限）时会打印错误并 sys.exit(1)，必须转成普通异常，否则整个程序退出
            try:
                self._http_server = make_server(self.host, self.port, self.app, threaded=True)
            except SystemExit:
                raise OSError(f'无法监听端口 {self.port}（可能已被占用或没有权限）') from None
        finally:
            # 恢复原始函数
            socket.getfqdn = _original_getfqdn

    def run(self):
        """在已绑定的端口上提供服务（阻塞，需先调用 bind）"""
        # 异步构建媒体索引和头像索引
        threading.Thread(target=self.media_index.build, daemon=True).start()
        threading.Thread(target=self.profile_images.build, daemon=True).start()

        self._http_server.serve_forever()

    def shutdown(self):
        """关闭服务器"""
        self.jobs.close()
        self.thumbnails.shutdown()
        self.integrity.shutdown()
        if self._http_server:
            self._http_server.shutdown()
            self._http_server.server_close()


def start_web_server(
    db: TweetDatabase,
    media_path: str,
    port: int = 5001,
    deleted_db: TweetDatabase = None,
    allow_delete: bool = False,
    whitelist_enabled: bool = False,
    whitelist_ips: list[str] | None = None,
    login_enabled: bool = False,
    login_accounts: list[dict] | None = None
) -> tuple:
    """
    启动 Web 服务器

    Args:
        db: 数据库实例
        media_path: 媒体文件路径
        port: 监听端口
        deleted_db: 删除库实例，用于过滤已删除的推文
        allow_delete: 是否允许远程删除推文
        whitelist_enabled: 是否启用访问白名单
        whitelist_ips: 可访问 IP 列表
        login_enabled: 是否启用网页登录
        login_accounts: 登录账户列表

    Returns:
        (成功, 错误信息或访问URL)
    """
    global _web_server, _server_thread, _is_running

    if _is_running:
        return False, "服务器已在运行"

    try:
        _web_server = WebServer(
            db,
            media_path,
            port=port,
            deleted_db=deleted_db,
            allow_delete=allow_delete,
            whitelist_enabled=whitelist_enabled,
            whitelist_ips=whitelist_ips,
            login_enabled=login_enabled,
            login_accounts=login_accounts
        )
        _web_server.bind()
        local_ip = _web_server.get_local_ip()

        _server_thread = threading.Thread(target=_web_server.run, daemon=True, name='web-server')
        _server_thread.start()
        _is_running = True
        logger.info('Web 服务器已启动: http://%s:%s', local_ip, port)

        return True, f"http://{local_ip}:{port}"
    except Exception as e:
        logger.error('Web 服务器启动失败（端口 %s）: %s', port, e)
        # 绑定失败时停掉 __init__ 里已启动的缩略图 worker
        if _web_server is not None:
            try:
                _web_server.shutdown()
            except Exception:
                pass
        _web_server = None
        return False, str(e)


def stop_running_jobs():
    """进程退出前结束下载。否则下载线程会把刚关掉的 aria2 又拉起来，留下无主进程"""
    if _web_server:
        try:
            _web_server.downloads.stop()
        except Exception:
            logger.exception('停止任务失败')


def stop_web_server():
    """停止 Web 服务器"""
    global _web_server, _server_thread, _is_running

    if not _is_running:
        return

    if _web_server:
        _web_server.shutdown()

    logger.info('Web 服务器已停止')
    _is_running = False
    _web_server = None
    _server_thread = None


def start_from_config() -> tuple:
    """按配置文件启动 Web 服务器，返回 (成功, 错误信息或访问URL)"""
    from app_config import load_config
    import src.utils.globals as globals_module

    config = load_config()
    return start_web_server(
        globals_module.db,
        config.get('download', 'base_path'),
        config.getint('webserver', 'port', fallback=5001),
        deleted_db=globals_module.ddb,
        allow_delete=config.getboolean('webserver', 'allow_delete', fallback=False),
        whitelist_enabled=config.getboolean('webserver', 'access_whitelist_enabled', fallback=False),
        whitelist_ips=normalize_whitelist_ips(config.get('webserver', 'access_whitelist_ips', fallback='')),
        login_enabled=config.getboolean('webserver', 'access_login_enabled', fallback=False),
        login_accounts=load_login_accounts(config)
    )


def restart_web_server() -> tuple:
    """按最新配置重启 Web 服务器，返回 (成功, 错误信息或访问URL)"""
    stop_web_server()
    return start_from_config()


def apply_config(config):
    """把配置里能热更新的项应用到运行中的服务器"""
    set_allow_delete(config.getboolean('webserver', 'allow_delete', fallback=False))
    set_access_control(
        whitelist_enabled=config.getboolean('webserver', 'access_whitelist_enabled', fallback=False),
        whitelist_ips=normalize_whitelist_ips(config.get('webserver', 'access_whitelist_ips', fallback='')),
        login_enabled=config.getboolean('webserver', 'access_login_enabled', fallback=False),
        login_accounts=load_login_accounts(config),
        anonymous_role=load_anonymous_role(config)
    )


def is_server_running() -> bool:
    """检查服务器是否在运行"""
    return _is_running


def get_server_url() -> str:
    """获取服务器访问 URL"""
    if _web_server and _is_running:
        local_ip = _web_server.get_local_ip()
        return f"http://{local_ip}:{_web_server.port}"
    return ""


def set_allow_delete(allow: bool):
    """设置是否允许远程删除推文"""
    if _web_server and _is_running:
        _web_server.allow_delete = allow


def set_access_control(
    whitelist_enabled: bool,
    whitelist_ips: list[str] | None = None,
    login_enabled: bool = False,
    login_accounts: list[dict] | None = None,
    anonymous_role: str | None = None
):
    """设置访问控制（运行中热更新）"""
    if _web_server and _is_running:
        _web_server.access.configure(
            whitelist_enabled=whitelist_enabled,
            whitelist_ips=whitelist_ips,
            login_enabled=login_enabled,
            login_accounts=login_accounts,
            anonymous_role=anonymous_role
        )


def is_cache_ready() -> bool:
    """检查媒体索引是否已构建完成"""
    return bool(_web_server and _web_server.media_index.ready)


def is_cache_building() -> bool:
    """检查媒体索引是否正在构建"""
    return bool(_web_server and _web_server.media_index.building)
