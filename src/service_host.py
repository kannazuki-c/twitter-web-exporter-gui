# -*- coding: utf-8 -*-
"""
后台服务进程（twegui.exe --service）：提供 Web 服务和下载，不加载 Qt，不需要桌面

可以由开机任务在无人登录时启动，也可以由桌面窗口启动。桌面窗口只是连接到这里的控制台，
关闭窗口不影响服务。
"""

import ctypes
import logging
import os
import secrets
import signal
import subprocess
import threading
import time
from ctypes import wintypes

from app_config import load_config
from file_lock import FileLock
from i18n import set_language
from service_client import clear_state, lock_file_path, service_command, write_state
from version import APP_VERSION

logger = logging.getLogger(__name__)

# 重启时新进程要等旧进程退出后才能拿到锁
_LOCK_TIMEOUT_SECONDS = 15

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_ALREADY_RUNNING = 2


class _MemoryCounters(ctypes.Structure):
    _fields_ = [
        ('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD), ('PeakWorkingSetSize', ctypes.c_size_t),
        ('WorkingSetSize', ctypes.c_size_t), ('QuotaPeakPagedPoolUsage', ctypes.c_size_t),
        ('QuotaPagedPoolUsage', ctypes.c_size_t), ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t),
        ('QuotaNonPagedPoolUsage', ctypes.c_size_t), ('PagefileUsage', ctypes.c_size_t),
        ('PeakPagefileUsage', ctypes.c_size_t),
    ]


def memory_usage_mb() -> int:
    """本进程占用的物理内存"""
    counters = _MemoryCounters()
    counters.cb = ctypes.sizeof(_MemoryCounters)
    kernel32 = ctypes.WinDLL('kernel32')
    psapi = ctypes.WinDLL('psapi')
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MemoryCounters), wintypes.DWORD]
    if not psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        return 0
    return counters.WorkingSetSize // (1024 * 1024)


class ServiceControl:
    """控制接口用到的令牌和退出信号"""

    def __init__(self, token: str):
        self.token = token
        self.started_at = time.time()
        self.stop_event = threading.Event()
        self.relaunch = False

    def request_stop(self, relaunch: bool = False):
        """稍后再退出，让当前这个请求的响应先发出去"""
        self.relaunch = self.relaunch or relaunch
        threading.Timer(0.2, self.stop_event.set).start()

    def reload(self):
        """重新读取可以热更新的配置"""
        import aria2_manager
        import webserver

        config = load_config()
        set_language(config.get('general', 'language'))
        webserver.apply_config(config)
        aria2_manager.apply_global_options(config)


def _check_media_path(media_path: str):
    """开机任务里看不到当前用户映射的网络驱动器（如 Z:），这种配置要在日志里说清楚"""
    if not os.path.isdir(media_path):
        logger.error('媒体目录不存在或无法访问: %s。开机任务里不能使用映射的网络驱动器，请改用 \\\\服务器\\共享 形式的路径',
                     media_path)


def _serve(token: str) -> int:
    control = ServiceControl(token)
    write_state({'state': 'starting', 'pid': os.getpid(), 'version': APP_VERSION})

    config = load_config()
    set_language(config.get('general', 'language'))

    # 打开数据库在这里发生，大库升级时会停留一段时间，这期间状态是 starting
    import src.utils.globals  # noqa: F401
    import aria2_manager
    import webserver

    _check_media_path(config.get('download', 'base_path'))

    webserver.set_service_control(control)
    webserver.set_restart_app_callback(lambda: control.request_stop(relaunch=True))

    success, result = webserver.start_from_config()
    if not success:
        logger.error('后台服务启动失败: %s', result)
        write_state({'state': 'failed', 'error': result})
        return EXIT_FAILED

    write_state({
        'state': 'running',
        'pid': os.getpid(),
        'version': APP_VERSION,
        'port': config.getint('webserver', 'port', fallback=5001),
        'token': token,
        'url': result,
    })
    logger.info('后台服务已就绪: %s (PID %s)', result, os.getpid())

    threading.Thread(target=aria2_manager.init_global_aria2_manager, daemon=True, name='aria2-start').start()

    def on_signal(_signum, _frame):
        control.stop_event.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGBREAK, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    # 带超时地等待，信号处理函数才有机会运行
    while not control.stop_event.wait(1):
        pass

    logger.info('后台服务正在退出')
    webserver.stop_running_jobs()
    webserver.stop_web_server()
    aria2_manager.shutdown_global_aria2_manager()
    clear_state()
    return EXIT_OK if not control.relaunch else _relaunch()


def _relaunch() -> int:
    """网页上的“重启主程序”：新进程会等到本进程释放锁后再继续"""
    try:
        subprocess.Popen(
            service_command(), cwd=os.getcwd(),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
        )
        return EXIT_OK
    except OSError:
        logger.exception('重启后台服务失败')
        return EXIT_FAILED


def run_service() -> int:
    lock = FileLock(lock_file_path())
    if not lock.acquire(_LOCK_TIMEOUT_SECONDS):
        logger.error('这个目录已经有一个后台服务在运行')
        return EXIT_ALREADY_RUNNING
    try:
        return _serve(secrets.token_urlsafe(32))
    except Exception as e:
        logger.exception('后台服务异常退出')
        write_state({'state': 'failed', 'error': str(e)})
        return EXIT_FAILED
    finally:
        lock.release()
