# -*- coding: utf-8 -*-
"""
Web 访问控制：IP 白名单、登录账户、角色

角色：
- admin：完整权限
- viewer：只能浏览。所有写操作，以及会暴露宿主机信息或操作宿主机的接口都不可用

未开启登录时没有身份信息，访问者的角色由配置 webserver.access_anonymous_role 决定
（默认 admin，与旧版本行为一致）。本机回环地址和桌面端内部请求始终是 admin。
"""

import base64
import hashlib
import ipaddress
import json
import logging
import re
import threading
import time

from flask import request, session
from werkzeug.security import check_password_hash, generate_password_hash

logger = logging.getLogger(__name__)

ROLE_ADMIN = 'admin'
ROLE_VIEWER = 'viewer'
ROLES = (ROLE_ADMIN, ROLE_VIEWER)

ACCOUNTS_CONFIG_KEY = 'access_accounts_b64'
LEGACY_ACCOUNTS_CONFIG_KEY = 'access_login_accounts_b64'
ANONYMOUS_ROLE_CONFIG_KEY = 'access_anonymous_role'

# 浏览器跨站请求带不上自定义请求头（需要预检，而服务端不放行），等于免费的 CSRF 防护
CSRF_HEADER = 'X-Requested-With'
INTERNAL_HEADER = 'X-Twegui-Internal-Request'

_SAFE_METHODS = ('GET', 'HEAD', 'OPTIONS')

# viewer 能调用的只读接口之外，这些 GET 接口也只给 admin：
# 它们会暴露宿主机路径、备份目的地或待下载列表
_ADMIN_READ_PREFIXES = (
    '/api/backup/',
    '/api/media_integrity/',
    '/api/thumbnail/',
    '/api/download/',
    '/api/events',
)

# 账号不存在时也计算一次哈希，避免通过响应时间判断账号是否存在
_DUMMY_HASH = generate_password_hash('twegui-dummy-password')


def normalize_whitelist_ips(whitelist_ips) -> list[str]:
    """标准化白名单 IP 列表（去重、过滤非法值）"""
    if whitelist_ips is None:
        return []

    if isinstance(whitelist_ips, str):
        raw_items = re.split(r"[\n,;]+", whitelist_ips)
    elif isinstance(whitelist_ips, (list, tuple, set)):
        raw_items = list(whitelist_ips)
    else:
        return []

    normalized_items = []
    seen = set()
    for item in raw_items:
        ip_text = str(item).strip()
        if not ip_text:
            continue
        try:
            addr = ipaddress.ip_address(ip_text)
            # 统一 IPv4 映射 IPv6 的表示，避免配置项和 remote_addr 不一致
            if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
                addr = addr.ipv4_mapped
            normalized_ip = str(addr)
        except ValueError:
            continue
        if normalized_ip in seen:
            continue
        seen.add(normalized_ip)
        normalized_items.append(normalized_ip)
    return normalized_items


def hash_password(password: str) -> str:
    return generate_password_hash(password)


def normalize_login_accounts(login_accounts) -> list[dict]:
    """标准化登录账户列表，结果总是 {'username', 'password_hash', 'role'}。

    传入 password（明文）时会在这里完成哈希，所以账户离开这个函数后不再含有明文密码。
    同名账户的不同密码都有效（旧版本允许这样配置）。
    """
    if not isinstance(login_accounts, (list, tuple, set)):
        return []

    normalized_accounts = []
    seen = set()
    for item in login_accounts:
        password_hash = ''
        role = ROLE_ADMIN
        if isinstance(item, dict):
            username = '' if item.get('username') is None else str(item.get('username'))
            password = item.get('password')
            password_hash = str(item.get('password_hash') or '')
            if item.get('role') in ROLES:
                role = item['role']
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            username = '' if item[0] is None else str(item[0])
            password = item[1]
        else:
            continue

        # 明文按 (账号, 密码) 去重，必须在加盐之前做
        key = (username, password_hash or ('plain', '' if password is None else str(password)))
        if key in seen:
            continue
        seen.add(key)
        if not password_hash:
            password_hash = hash_password('' if password is None else str(password))
        normalized_accounts.append({
            'username': username,
            'password_hash': password_hash,
            'role': role
        })

    return normalized_accounts


def encode_login_accounts(login_accounts) -> str:
    """将登录账户列表编码为可安全保存到 ini 的文本"""
    normalized_accounts = normalize_login_accounts(login_accounts)
    payload = json.dumps(normalized_accounts, ensure_ascii=False, separators=(',', ':'))
    return base64.b64encode(payload.encode('utf-8')).decode('ascii')


def decode_login_accounts(encoded_text: str) -> list[dict]:
    """从 ini 文本中解码登录账户列表（兼容旧版的明文 JSON 和 base64 明文，解码后已是哈希）"""
    encoded_text = (encoded_text or '').strip()
    if not encoded_text:
        return []

    decoded_text = ''
    try:
        decoded_text = base64.b64decode(encoded_text.encode('ascii')).decode('utf-8')
    except Exception:
        decoded_text = encoded_text

    try:
        data = json.loads(decoded_text)
    except Exception:
        return []

    return normalize_login_accounts(data)


def session_fingerprint(account: dict) -> str:
    """会话绑定到具体账户：重置密码后旧会话失效；同名账户各按自己的角色生效"""
    return hashlib.sha256(account['password_hash'].encode('utf-8')).hexdigest()[:16]


def load_login_accounts(config) -> list[dict]:
    """读取登录账户。发现旧版明文账户时迁移为哈希，并清除配置里的明文"""
    accounts = decode_login_accounts(config.get('webserver', ACCOUNTS_CONFIG_KEY, fallback=''))
    if accounts:
        return accounts

    legacy_text = config.get('webserver', LEGACY_ACCOUNTS_CONFIG_KEY, fallback='')
    if not legacy_text.strip():
        return []

    from app_config import update_config

    accounts = decode_login_accounts(legacy_text)
    update_config({'webserver': {
        ACCOUNTS_CONFIG_KEY: encode_login_accounts(accounts),
        LEGACY_ACCOUNTS_CONFIG_KEY: '',
    }})
    logger.info('已将 %d 个登录账户的密码迁移为哈希存储', len(accounts))
    return accounts


def load_anonymous_role(config) -> str:
    role = config.get('webserver', ANONYMOUS_ROLE_CONFIG_KEY, fallback=ROLE_ADMIN)
    return role if role in ROLES else ROLE_ADMIN


class LoginThrottle:
    """按来源 IP 限制登录失败次数：窗口内失败过多时进入冷却"""

    def __init__(self, max_failures: int = 5, window: float = 300, cooldown: float = 60, clock=time.monotonic):
        self._max_failures = max_failures
        self._window = window
        self._cooldown = cooldown
        self._clock = clock
        self._lock = threading.Lock()
        self._failures = {}  # ip -> [失败时刻]
        self._locked_until = {}  # ip -> 冷却结束时刻

    def retry_after(self, ip: str) -> int:
        """仍处于冷却时返回剩余秒数，否则返回 0"""
        with self._lock:
            until = self._locked_until.get(ip, 0)
            remaining = until - self._clock()
            if remaining > 0:
                return int(remaining) + 1
            self._locked_until.pop(ip, None)
            return 0

    def record_failure(self, ip: str):
        now = self._clock()
        with self._lock:
            # 顺带淘汰过期记录，避免长期运行时字典增长
            for key in [k for k, v in self._failures.items() if not v or now - v[-1] > self._window]:
                del self._failures[key]
            failures = [t for t in self._failures.get(ip, []) if now - t <= self._window]
            failures.append(now)
            if len(failures) >= self._max_failures:
                self._locked_until[ip] = now + self._cooldown
                failures = []
            self._failures[ip] = failures

    def record_success(self, ip: str):
        with self._lock:
            self._failures.pop(ip, None)
            self._locked_until.pop(ip, None)


def normalize_ip(ip_text: str) -> str:
    """标准化客户端 IP 文本"""
    ip_text = (ip_text or '').strip()
    if not ip_text:
        return ''
    try:
        addr = ipaddress.ip_address(ip_text)
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
            addr = addr.ipv4_mapped
        return str(addr)
    except ValueError:
        return ip_text


def is_loopback_ip(ip_text: str) -> bool:
    normalized = normalize_ip(ip_text)
    if not normalized:
        return False
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def sanitize_next_path(path_text: str) -> str:
    """标准化登录后跳转路径，避免外部跳转"""
    path_text = (path_text or '').strip()
    if not path_text:
        return '/'
    if not path_text.startswith('/'):
        return '/'
    if path_text.startswith('//') or path_text.startswith('/\\'):
        return '/'
    if path_text.startswith('/login'):
        return '/'
    if path_text.startswith('/logout'):
        return '/'
    return path_text


class AccessControl:
    """访问控制的运行时状态，可在运行中热更新"""

    def __init__(self):
        self.whitelist_enabled = False
        self.whitelist_ips = []
        self._whitelist_ip_set = set()
        self.login_enabled = False
        self.login_accounts = []
        self._accounts_by_name = {}
        self.anonymous_role = ROLE_ADMIN
        self.throttle = LoginThrottle()

    def configure(self, whitelist_enabled, whitelist_ips=None, login_enabled=False, login_accounts=None,
                  anonymous_role=None):
        self.whitelist_enabled = bool(whitelist_enabled)
        self.whitelist_ips = normalize_whitelist_ips(whitelist_ips)
        self._whitelist_ip_set = set(self.whitelist_ips)
        self.login_enabled = bool(login_enabled)
        self.login_accounts = normalize_login_accounts(login_accounts)
        accounts_by_name = {}
        for account in self.login_accounts:
            accounts_by_name.setdefault(account['username'], []).append(account)
        self._accounts_by_name = accounts_by_name
        if anonymous_role in ROLES:
            self.anonymous_role = anonymous_role

    @property
    def accounts_configured(self) -> bool:
        return bool(self.login_accounts)

    # ---- 请求来源 ----

    @staticmethod
    def client_ip() -> str:
        """提取客户端 IP（使用直连地址，避免伪造请求头绕过白名单）"""
        return normalize_ip(request.remote_addr or '')

    def is_ip_allowed(self) -> bool:
        """第一层：IP 白名单"""
        if not self.whitelist_enabled:
            return True
        client_ip = self.client_ip()
        # 本地回环始终放行，避免影响桌面端自身检测与控制
        if is_loopback_ip(client_ip):
            return True
        return bool(client_ip) and client_ip in self._whitelist_ip_set

    def is_internal_request(self) -> bool:
        """桌面端内部请求（用于本地状态检测与控制）"""
        if not is_loopback_ip(self.client_ip()):
            return False
        return (request.headers.get(INTERNAL_HEADER, '') or '').strip() == '1'

    # ---- 登录 ----

    def verify(self, username: str, password: str):
        """校验账号密码，返回匹配的账户或 None"""
        username = '' if username is None else str(username)
        password = '' if password is None else str(password)
        accounts = self._accounts_by_name.get(username)
        if not accounts:
            check_password_hash(_DUMMY_HASH, password)
            return None
        for account in accounts:
            if check_password_hash(account['password_hash'], password):
                return account
        return None

    def session_account(self):
        """当前会话对应的账户。账户被删除后会话随之失效"""
        if session.get('access_control_authenticated') is not True:
            return None
        fingerprint = session.get('access_control_account')
        for account in self._accounts_by_name.get(session.get('access_control_username'), ()):
            if session_fingerprint(account) == fingerprint:
                return account
        return None

    def is_login_satisfied(self) -> bool:
        """第二层：用户登录"""
        if not self.login_enabled:
            return True
        if (request.path or '/') in ('/login', '/logout', '/favicon.ico', '/manifest.webmanifest'):
            return True
        if self.is_internal_request():
            return True
        return self.session_account() is not None

    # ---- 权限 ----

    def current_role(self) -> str:
        if self.is_internal_request():
            return ROLE_ADMIN
        if self.login_enabled:
            account = self.session_account()
            return account['role'] if account else ROLE_VIEWER
        if is_loopback_ip(self.client_ip()):
            return ROLE_ADMIN
        return self.anonymous_role

    def is_admin(self) -> bool:
        return self.current_role() == ROLE_ADMIN

    def current_username(self) -> str:
        if not self.login_enabled:
            return ''
        account = self.session_account()
        return account['username'] if account else ''

    @staticmethod
    def requires_admin(method: str, path: str) -> bool:
        """默认拒绝：/api/ 下所有写操作都要 admin，新增接口不会被漏掉"""
        if not path.startswith('/api/'):
            return False
        if method not in _SAFE_METHODS:
            return True
        return path.startswith(_ADMIN_READ_PREFIXES)

    def passes_csrf_check(self) -> bool:
        """写操作必须带自定义请求头。未开启登录时没有 Cookie 保护，这一层尤其重要"""
        if request.method in _SAFE_METHODS or not request.path.startswith('/api/'):
            return True
        return bool(request.headers.get(CSRF_HEADER)) or self.is_internal_request()
