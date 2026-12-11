# -*- coding: utf-8 -*-
"""
后台服务的发现和控制。桌面窗口通过这里连接服务；不依赖 Qt，也不依赖 Flask

服务进程启动时先拿到 twegui_service.lock，再把端口和令牌写进 twegui_service.json。两个文件都在
工作目录下，所以同一份数据只会有一个服务，不同目录的副本互不影响。
"""

import json
import logging
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

from app_signal import CONSOLE_QUIT, send_signal
from file_lock import FileLock

logger = logging.getLogger(__name__)

STATE_FILE_NAME = 'twegui_service.json'
LOCK_FILE_NAME = 'twegui_service.lock'
TRAY_LOCK_FILE_NAME = 'twegui_tray.lock'
CONSOLE_LOCK_FILE_NAME = 'twegui_console.lock'

TOKEN_HEADER = 'X-Twegui-Service-Token'
INTERNAL_HEADER = 'X-Twegui-Internal-Request'

STOPPED = 'stopped'
STARTING = 'starting'
RUNNING = 'running'

_STOP_TIMEOUT_SECONDS = 30
# 从发起启动到进程拿到锁的时间，慢机器冷启动时也要够用
_START_TIMEOUT_SECONDS = 30
_TASK_START_TIMEOUT_SECONDS = 12
_UNRESPONSIVE_GRACE_SECONDS = 3
_KILL_WAIT_SECONDS = 10
_CONSOLE_EXIT_TIMEOUT_SECONDS = 5

# 本机请求不能走系统代理
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def state_file_path() -> str:
    return os.path.join(os.getcwd(), STATE_FILE_NAME)


def lock_file_path() -> str:
    return os.path.join(os.getcwd(), LOCK_FILE_NAME)


def tray_lock_path() -> str:
    return os.path.join(os.getcwd(), TRAY_LOCK_FILE_NAME)


def console_lock_path() -> str:
    return os.path.join(os.getcwd(), CONSOLE_LOCK_FILE_NAME)


def write_state(state: dict):
    """先写临时文件再替换，读取方不会看到写了一半的内容"""
    path = state_file_path()
    tmp_path = f'{path}.{os.getpid()}.tmp'
    with open(tmp_path, 'w', encoding='utf-8') as f:
        json.dump(state, f, ensure_ascii=False)
    for attempt in range(20):
        try:
            os.replace(tmp_path, path)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


def read_state() -> dict:
    try:
        with open(state_file_path(), encoding='utf-8') as f:
            state = json.load(f)
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def clear_state():
    try:
        os.remove(state_file_path())
    except OSError:
        pass


def self_command(*args: str) -> list:
    """启动本程序的命令行"""
    if getattr(sys, 'frozen', False):
        return [sys.executable, *args]
    return [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'main.py'), *args]


def service_command() -> list:
    """启动后台服务的命令行"""
    return self_command('--service')


def spawn_self(*args: str):
    """启动独立于当前进程的新进程：调用方退出后它继续运行"""
    subprocess.Popen(
        self_command(*args),
        cwd=os.getcwd(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
    )


def spawn_service():
    spawn_self('--service')


def wait_until_released(lock_path: str, timeout: float) -> bool:
    """等持有这把锁的进程退出"""
    lock = FileLock(lock_path)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not lock.is_held_elsewhere():
            return True
        time.sleep(0.1)
    return not lock.is_held_elsewhere()


def shutdown_everything(client) -> tuple:
    """关闭控制台窗口并停止服务，之后程序文件就可以替换了"""
    send_signal(CONSOLE_QUIT)
    ok, error = client.stop()
    wait_until_released(console_lock_path(), _CONSOLE_EXIT_TIMEOUT_SECONDS)
    return ok, error


class ServiceClient:
    def request(self, endpoint: str, method: str = 'GET', payload: dict = None, timeout: float = 2.0) -> tuple:
        """调用服务的接口，返回 (是否成功, 响应内容)"""
        state = read_state()
        port = state.get('port')
        if not port:
            return False, {'error': 'service is not running'}

        data = None
        headers = {INTERNAL_HEADER: '1', TOKEN_HEADER: state.get('token', '')}
        if payload is not None:
            data = json.dumps(payload).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        req = urllib.request.Request(f'http://127.0.0.1:{port}{endpoint}', data=data, headers=headers, method=method)
        try:
            with _opener.open(req, timeout=timeout) as response:
                raw = response.read().decode('utf-8')
                return True, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            try:
                body = e.read().decode('utf-8')
                return False, json.loads(body) if body else {'error': str(e)}
            except ValueError:
                return False, {'error': str(e)}
        except Exception as e:
            return False, {'error': str(e)}

    def is_alive(self) -> bool:
        """服务进程是否存在（包括还没开始监听端口的启动阶段）"""
        return FileLock(lock_file_path()).is_held_elsewhere()

    def probe(self) -> dict:
        """查询当前状态

        Returns:
            {'state': stopped|starting|running, 'status': 服务上报的详情, 'error': 上次启动失败的原因}
        """
        if not self.is_alive():
            return {'state': STOPPED, 'status': {}, 'error': read_state().get('error', '')}
        ok, status = self.request('/api/service/status')
        if ok:
            return {'state': RUNNING, 'status': status, 'error': ''}
        if read_state().get('state') == RUNNING:
            # 已经开始服务了，只是这一次没响应，比如正忙。stale 表示 status 不可用，调用方沿用上一次的
            return {'state': RUNNING, 'status': {}, 'error': '', 'stale': True}
        return {'state': STARTING, 'status': {}, 'error': ''}

    def start(self) -> tuple:
        """启动服务，等到进程运行起来（不等 Web 就绪）。优先走开机任务，这样服务不会随当前用户注销而退出"""
        from boot_task import run_boot_task

        if self.is_alive():
            return True, ''
        clear_state()
        started_by_task = run_boot_task()
        if not started_by_task:
            try:
                spawn_service()
            except OSError as e:
                logger.exception('启动后台服务失败')
                return False, str(e)

        started_at = time.monotonic()
        while time.monotonic() - started_at < _START_TIMEOUT_SECONDS:
            if self.is_alive():
                return True, ''
            error = read_state().get('error')
            if error:
                return False, error
            # 任务可能接受了启动请求却跑不起来，比如账户密码改过了
            if started_by_task and time.monotonic() - started_at > _TASK_START_TIMEOUT_SECONDS:
                logger.warning('开机任务没有启动服务，改为直接启动')
                started_by_task = False
                spawn_service()
            time.sleep(0.1)
        return False, 'timeout'

    def stop(self, timeout: float = _STOP_TIMEOUT_SECONDS) -> tuple:
        """请求服务退出，并等到它真正结束。不响应时强制结束：SQLite 的未提交事务会自动回滚"""
        if not self.is_alive():
            return True, ''
        # 接口不通时服务多半还没开始监听，或者已经卡住
        ok, _data = self.request('/api/service/stop', method='POST', timeout=5.0)
        if self._wait_until_gone(timeout if ok else _UNRESPONSIVE_GRACE_SECONDS):
            return True, ''

        pid = read_state().get('pid')
        if pid:
            logger.warning('后台服务没有响应，强制结束 PID %s', pid)
            subprocess.run(['taskkill', '/F', '/T', '/PID', str(pid)], capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)
            if self._wait_until_gone(_KILL_WAIT_SECONDS):
                clear_state()
                return True, ''
        return False, 'timeout'

    def _wait_until_gone(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.is_alive():
                return True
            time.sleep(0.1)
        return not self.is_alive()

    def restart(self) -> tuple:
        ok, error = self.stop()
        if not ok:
            return False, error
        return self.start()

    def reload(self) -> tuple:
        """让运行中的服务重新读取配置；服务没运行时无事可做"""
        if not self.is_alive():
            return True, {}
        return self.request('/api/service/reload', method='POST', timeout=5.0)

    def refresh_media_index(self) -> tuple:
        """桌面端下载了文件之后，让服务重新扫描媒体目录"""
        if not self.is_alive():
            return True, {}
        return self.request('/api/refresh_cache', method='POST', timeout=60.0)
