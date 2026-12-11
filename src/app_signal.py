# -*- coding: utf-8 -*-
"""
同一份数据目录下几个进程之间的简单通知（Windows 命名事件）

托盘要让控制台窗口退出，再次打开程序时要让已有的窗口显示出来。事件名带上目录的哈希，
不同目录的副本互不影响。
"""

import ctypes
import hashlib
import os
from ctypes import wintypes

CONSOLE_SHOW = 'console-show'
CONSOLE_QUIT = 'console-quit'
TRAY_QUIT = 'tray-quit'

_WAIT_OBJECT_0 = 0
_WAIT_TIMEOUT = 0x102

_kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
_kernel32.CreateEventW.restype = wintypes.HANDLE
_kernel32.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.SetEvent.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.WaitForMultipleObjects.restype = wintypes.DWORD
_kernel32.WaitForMultipleObjects.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE), wintypes.BOOL, wintypes.DWORD]


def _event_name(kind: str) -> str:
    digest = hashlib.md5(os.path.normcase(os.getcwd()).encode('utf-8')).hexdigest()[:16]
    return f'Local\\twegui-{kind}-{digest}'


def _open_event(kind: str):
    # 自动复位：一次通知只唤醒一次等待
    handle = _kernel32.CreateEventW(None, False, False, _event_name(kind))
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    return handle


def send_signal(kind: str):
    """通知对方。没有进程在监听时事件随句柄一起消失，不会留到下一次"""
    handle = _open_event(kind)
    try:
        _kernel32.SetEvent(handle)
    finally:
        _kernel32.CloseHandle(handle)


class SignalListener:
    def __init__(self, kinds: list):
        self.kinds = list(kinds)
        self._handles = (wintypes.HANDLE * len(self.kinds))(*[_open_event(kind) for kind in self.kinds])

    def wait(self, timeout_ms: int):
        """等待任意一个通知，返回它的名字；超时返回 None"""
        result = _kernel32.WaitForMultipleObjects(len(self.kinds), self._handles, False, timeout_ms)
        index = result - _WAIT_OBJECT_0
        if 0 <= index < len(self.kinds):
            return self.kinds[index]
        return None

    def close(self):
        for handle in self._handles:
            _kernel32.CloseHandle(handle)
        self._handles = (wintypes.HANDLE * 0)()
        self.kinds = []
