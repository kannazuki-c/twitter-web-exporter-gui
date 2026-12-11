# -*- coding: utf-8 -*-
"""
开机任务：用 Windows 任务计划程序在开机时启动后台服务，不需要有人登录桌面

注册任务需要管理员权限和账户密码，由 boot_task.ps1 在提权的 PowerShell 窗口里完成，
密码只经过系统的凭据输入框，不经过本程序。
"""

import ctypes
import logging
import os
import re
import subprocess
import sys

import winreg

from service_client import self_command, service_command

logger = logging.getLogger(__name__)

TASK_NAME = 'twegui'

_RUN_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'
_RUN_VALUE = 'twegui-tray'

_NO_WINDOW = subprocess.CREATE_NO_WINDOW


def _schtasks(*args: str, timeout: float = 10.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        ['schtasks', *args], capture_output=True, timeout=timeout, creationflags=_NO_WINDOW
    )


def _decode(data: bytes) -> str:
    # schtasks /xml 输出 UTF-16；其他输出是系统代码页
    if data[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return data.decode('utf-16')
    for encoding in ('utf-8', 'mbcs'):
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode('latin-1')


def parse_task_xml(xml: str) -> dict:
    def field(tag: str) -> str:
        match = re.search(rf'<{tag}>(.*?)</{tag}>', xml, re.S)
        return match.group(1).strip() if match else ''

    return {
        'command': field('Command'),
        'arguments': field('Arguments'),
        'working_dir': field('WorkingDirectory'),
        'user': field('UserId'),
        'logon_type': field('LogonType'),
    }


def query_boot_task() -> dict:
    """读取已注册的开机任务，没有注册或没有权限读取时返回空字典"""
    try:
        result = _schtasks('/query', '/tn', TASK_NAME, '/xml')
    except (OSError, subprocess.SubprocessError):
        return {}
    if result.returncode != 0:
        return {}
    return parse_task_xml(_decode(result.stdout))


def _same_path(left: str, right: str) -> bool:
    return os.path.normcase(os.path.normpath(left)) == os.path.normcase(os.path.normpath(right))


def is_task_for_this_directory(task: dict) -> bool:
    """任务是否指向当前数据目录。另一份副本不能启动它：启动的会是别的目录里的服务"""
    return bool(task) and bool(task.get('working_dir')) and _same_path(task['working_dir'], os.getcwd())


def run_boot_task() -> bool:
    """通过任务计划程序启动服务，这样它和开机时一样运行，不依附于当前登录会话"""
    if not is_task_for_this_directory(query_boot_task()):
        return False
    try:
        result = _schtasks('/run', '/tn', TASK_NAME)
    except (OSError, subprocess.SubprocessError):
        return False
    if result.returncode != 0:
        logger.warning('无法通过开机任务启动服务: %s', _decode(result.stderr).strip())
        return False
    return True


def tray_autostart_command() -> str:
    return subprocess.list2cmdline(self_command('--tray', '--workdir', os.getcwd()))


def is_tray_autostart_enabled() -> bool:
    """当前用户登录时是否自动显示这个目录的托盘"""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            value, _kind = winreg.QueryValueEx(key, _RUN_VALUE)
    except OSError:
        return False
    return value == tray_autostart_command()


def set_tray_autostart(enabled: bool):
    """写当前用户的启动项，不需要管理员权限"""
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, _RUN_VALUE, 0, winreg.REG_SZ, tray_autostart_command())
        else:
            try:
                winreg.DeleteValue(key, _RUN_VALUE)
            except FileNotFoundError:
                pass


def script_path() -> str:
    if getattr(sys, 'frozen', False):
        return os.path.join(sys._MEIPASS, 'boot_task.ps1')
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'scripts', 'boot_task.ps1')


def current_account() -> str:
    domain = os.environ.get('USERDOMAIN', '')
    user = os.environ.get('USERNAME', '')
    return f'{domain}\\{user}' if domain else user


def _quote(value: str) -> str:
    return '"' + value.replace('"', '\\"') + '"'


def build_script_arguments(action: str) -> str:
    command = service_command()
    arguments = [
        '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', _quote(script_path()),
        '-Action', action, '-TaskName', TASK_NAME,
    ]
    if action == 'Install':
        arguments += [
            '-Exe', _quote(command[0]),
            '-Arguments', _quote(subprocess.list2cmdline(command[1:]).replace('"', "'")),
            '-WorkDir', _quote(os.getcwd()),
            # 提权后当前用户可能变成另一个管理员账户，这里传入实际要运行服务的账户
            '-Account', _quote(current_account()),
        ]
    return ' '.join(arguments)


def launch_script(action: str) -> bool:
    """弹出 UAC 确认，在提权的 PowerShell 窗口里运行脚本。action 是 Install 或 Uninstall"""
    result = ctypes.windll.shell32.ShellExecuteW(None, 'runas', 'powershell.exe', build_script_arguments(action), None, 1)
    # 返回值大于 32 表示成功；用户在 UAC 里选“否”时是 5
    return result > 32
