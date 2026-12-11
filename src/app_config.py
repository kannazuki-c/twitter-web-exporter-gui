# -*- coding: utf-8 -*-
"""
配置文件读写和下载目录规则。不依赖 Qt，后台服务和桌面端共用

后台服务和桌面窗口是两个进程，会同时读写同一份 ini：写入时用文件锁串行化，读取时遇到
对方正在替换文件就重试。读取失败必须报错，不能当作空配置，否则补默认值时会把真实配置覆盖掉。
"""

import configparser
import datetime
import logging
import os
import threading
import time
from contextlib import contextmanager

from file_lock import FileLock

logger = logging.getLogger(__name__)

_LOCK_TIMEOUT_SECONDS = 10
_IO_RETRIES = 40
_IO_RETRY_DELAY = 0.05

# 同一进程内的线程先过这把锁，再由最外层去拿跨进程的文件锁
_config_lock = threading.RLock()
_write_depth = 0


def get_config_path():
    """获取配置文件路径"""
    return os.path.join(os.getcwd(), "twegui_conf.ini")


@contextmanager
def _exclusive_write():
    """持有期间其他线程和进程都不能写配置"""
    global _write_depth
    with _config_lock:
        file_lock = None
        if _write_depth == 0:
            file_lock = FileLock(get_config_path() + '.lock')
            if not file_lock.acquire(_LOCK_TIMEOUT_SECONDS):
                logger.warning('等待配置文件锁超时，继续写入')
                file_lock = None
        _write_depth += 1
        try:
            yield
        finally:
            _write_depth -= 1
            if file_lock is not None:
                file_lock.release()


def _read_file(config: configparser.ConfigParser, path: str):
    """读取已存在的配置文件。configparser.read 会吞掉打开失败，所以这里自己打开"""
    for attempt in range(_IO_RETRIES):
        try:
            with open(path, encoding='utf-8') as f:
                config.read_file(f, source=path)
            return
        except OSError:
            # Windows 上另一个进程替换文件的瞬间可能打不开
            if attempt == _IO_RETRIES - 1:
                raise
            time.sleep(_IO_RETRY_DELAY)


def _apply_defaults(config: configparser.ConfigParser) -> bool:
    """补齐缺失的配置项，返回是否有改动"""
    need_save = False

    # 下载配置节
    if not config.has_section('download'):
        config.add_section('download')
        need_save = True

    # 设置默认值
    if not config.has_option('download', 'batch_number'):
        config.set('download', 'batch_number', '1')
        need_save = True

    if not config.has_option('download', 'base_path'):
        config.set('download', 'base_path', os.path.join(os.getcwd(), "downloads"))
        need_save = True

    # pbs.twimg.com 图片 orig 404 兜底重试（默认启用）
    if not config.has_option('download', 'pbs_404_retry_enabled'):
        config.set('download', 'pbs_404_retry_enabled', 'True')
        need_save = True

    # 数据库配置节
    if not config.has_section('database'):
        config.add_section('database')
        need_save = True

    if not config.has_option('database', 'main_db'):
        config.set('database', 'main_db', 'tweets.sqlite')
        need_save = True

    if not config.has_option('database', 'deleted_db'):
        config.set('database', 'deleted_db', 'deleted.sqlite')
        need_save = True

    # 通用配置节
    if not config.has_section('general'):
        config.add_section('general')
        need_save = True

    # 语言设置，默认为英文
    if not config.has_option('general', 'language'):
        config.set('general', 'language', 'en')
        need_save = True

    # Web 服务器配置节
    if not config.has_section('webserver'):
        config.add_section('webserver')
        need_save = True

    # 自动启动设置，默认为 False
    if not config.has_option('webserver', 'auto_start'):
        config.set('webserver', 'auto_start', 'False')
        need_save = True

    # 端口设置，默认为 5001
    if not config.has_option('webserver', 'port'):
        config.set('webserver', 'port', '5001')
        need_save = True

    # 访问白名单开关，默认为 False
    if not config.has_option('webserver', 'access_whitelist_enabled'):
        config.set('webserver', 'access_whitelist_enabled', 'False')
        need_save = True

    # 访问白名单 IP 列表
    if not config.has_option('webserver', 'access_whitelist_ips'):
        config.set('webserver', 'access_whitelist_ips', '')
        need_save = True

    # 用户登录开关，默认为 False
    if not config.has_option('webserver', 'access_login_enabled'):
        config.set('webserver', 'access_login_enabled', 'False')
        need_save = True

    # 登录账户（base64 编码的 JSON，密码为哈希）
    if not config.has_option('webserver', 'access_accounts_b64'):
        config.set('webserver', 'access_accounts_b64', '')
        need_save = True

    # 未开启登录时局域网访问者的角色：admin 或 viewer
    if not config.has_option('webserver', 'access_anonymous_role'):
        config.set('webserver', 'access_anonymous_role', 'admin')
        need_save = True

    # aria2 配置节
    if not config.has_section('aria2'):
        config.add_section('aria2')
        need_save = True

    # 最大并发下载数
    if not config.has_option('aria2', 'max_concurrent_downloads'):
        config.set('aria2', 'max_concurrent_downloads', '8')
        need_save = True

    # 全局速度限制 (0=不限制，单位MB/s)
    if not config.has_option('aria2', 'max_overall_download_limit'):
        config.set('aria2', 'max_overall_download_limit', '0')
        need_save = True

    # 每服务器连接数
    if not config.has_option('aria2', 'max_connection_per_server'):
        config.set('aria2', 'max_connection_per_server', '4')
        need_save = True

    # 文件分片数
    if not config.has_option('aria2', 'split'):
        config.set('aria2', 'split', '4')
        need_save = True

    # 超时时间（秒）
    if not config.has_option('aria2', 'timeout'):
        config.set('aria2', 'timeout', '60')
        need_save = True

    return need_save


def _load() -> tuple:
    config = configparser.ConfigParser()
    config_path = get_config_path()
    config_existed = os.path.exists(config_path)
    if config_existed:
        _read_file(config, config_path)
    need_save = _apply_defaults(config)
    return config, need_save and config_existed


def load_config():
    """加载配置文件"""
    with _config_lock:
        config, need_save = _load()
        if not need_save:
            return config
        # 旧配置缺字段时写回。拿到写锁后重新读取，不覆盖另一个进程刚写入的值
        try:
            with _exclusive_write():
                config, need_save = _load()
                if need_save:
                    _write(config)
        except OSError:
            logger.warning('无法写回配置默认值', exc_info=True)
        return config


def _write(config):
    config_path = get_config_path()
    tmp_path = config_path + '.tmp'
    with open(tmp_path, 'w', encoding='utf-8') as f:
        config.write(f)
    for attempt in range(_IO_RETRIES):
        try:
            os.replace(tmp_path, config_path)
            return
        except PermissionError:
            # 目标文件正被另一个进程读取时不能替换
            if attempt == _IO_RETRIES - 1:
                raise
            time.sleep(_IO_RETRY_DELAY)


def save_config(config):
    """整份保存配置文件（先写临时文件再替换，避免写一半时崩溃导致配置损坏）。

    只改个别键时请用 update_config，否则会用旧副本覆盖其他地方刚写入的值。
    """
    with _exclusive_write():
        _write(config)


def update_config(values: dict) -> configparser.ConfigParser:
    """在最新的配置上修改指定键并写回，返回写回后的配置。

    :param values: {section: {option: value}}，value 会被转为字符串。
    """
    with _exclusive_write():
        config, _need_save = _load()
        for section, options in values.items():
            if not config.has_section(section):
                config.add_section(section)
            for option, value in options.items():
                config.set(section, option, str(value))
        _write(config)
        return config


# 图片子目录名：固定值，不随界面语言变化，否则切换语言后同一批次会分散到两个目录
PHOTO_DIR_NAME = "图"


def get_download_path(base_path, file_type, batch_number):
    """获取下载路径

    Args:
        base_path: 基础路径
        file_type: 文件类型 (photo/video)
        batch_number: 批号

    Returns:
        完整的下载路径
    """
    year = datetime.datetime.now().year
    batch_dir = f"{year}.G{batch_number}"

    if file_type == "photo":
        # 图片路径: base_path/年份.G批号/图
        return os.path.join(base_path, batch_dir, PHOTO_DIR_NAME)
    # 视频路径: base_path/年份.G批号
    return os.path.join(base_path, batch_dir)
