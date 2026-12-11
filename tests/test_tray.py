"""托盘：状态显示、一键退出、进程间通知、登录自启"""
import os
import subprocess
import sys
import threading
import time

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtGui import QIcon, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAIN = os.path.join(ROOT, 'src', 'main.py')

RUNNING_UPDATE = {'state': 'running', 'error': '', 'status': {
    'pid': 1, 'memory_mb': 74, 'url': 'http://192.168.1.100:5001', 'active_jobs': [],
}}
STOPPED_UPDATE = {'state': 'stopped', 'status': {}, 'error': ''}


class FakeClient:
    def __init__(self):
        self.calls = []
        self.stop_result = (True, '')

    def start(self):
        self.calls.append('start')
        return True, ''

    def stop(self):
        self.calls.append('stop')
        return self.stop_result

    def restart(self):
        self.calls.append('restart')
        return True, ''


@pytest.fixture(scope='module')
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def tray(qapp, monkeypatch):
    import tray_app

    pixmap = QPixmap(32, 32)
    pixmap.fill()
    quits = []
    warnings = []
    monkeypatch.setattr(tray_app.QMessageBox, 'warning', lambda *args: warnings.append(args))

    client = FakeClient()
    controller = tray_app.TrayController(client, QIcon(pixmap), lambda: quits.append(1))
    controller.fake = client
    controller.quits = quits
    controller.warnings = warnings
    controller.module = tray_app

    def settle():
        deadline = time.monotonic() + 10
        while controller._threads and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.01)
        qapp.processEvents()

    controller.settle = settle
    yield controller
    settle()
    controller.tray.hide()


def test_status_is_shown_in_menu_and_tooltip(tray):
    tray.on_service_update(RUNNING_UPDATE)
    assert '74 MB' in tray.status_action.text()
    assert '74 MB' in tray.tray.toolTip()
    assert tray.open_web_action.isEnabled()
    assert tray.start_action.text() == tray.module.t('tray_restart_service')

    tray.on_service_update(STOPPED_UPDATE)
    assert tray.status_action.text() == tray.module.t('web_server_status_off')
    assert tray.open_web_action.isEnabled() is False
    assert tray.stop_action.isEnabled() is False
    assert tray.start_action.text() == tray.module.t('tray_start_service')


def test_icon_differs_by_state(qapp):
    import tray_app

    pixmap = QPixmap(32, 32)
    pixmap.fill()
    images = {
        state: tray_app.status_icon(QIcon(pixmap), state).pixmap(64, 64).toImage()
        for state in tray_app.STATE_COLORS
    }
    assert len({image.pixelColor(48, 48).name() for image in images.values()}) == 3


def test_unexpected_stop_notifies(tray, monkeypatch):
    messages = []
    monkeypatch.setattr(tray.tray, 'showMessage', lambda *args: messages.append(args))

    tray.on_service_update(RUNNING_UPDATE)
    tray.on_service_update(STOPPED_UPDATE)

    assert len(messages) == 1


def test_stop_from_menu_does_not_notify(tray, monkeypatch):
    messages = []
    monkeypatch.setattr(tray.tray, 'showMessage', lambda *args: messages.append(args))

    tray.on_service_update(RUNNING_UPDATE)
    tray.stop_service()
    tray.settle()
    tray.on_service_update(STOPPED_UPDATE)

    assert tray.fake.calls == ['stop']
    assert messages == []


def test_exit_stops_service_and_quits(tray, workdir):
    tray.on_service_update(RUNNING_UPDATE)
    tray.exit_with_confirmation()
    tray.settle()

    assert tray.fake.calls == ['stop']
    assert tray.quits == [1]


def test_failed_exit_keeps_the_tray(tray, workdir):
    """服务还在时图标不能消失，否则会以为已经退干净了"""
    tray.fake.stop_result = (False, 'timeout')
    tray.exit_with_confirmation()
    tray.settle()

    assert tray.quits == []
    assert tray.exiting is False
    assert tray.exit_action.isEnabled()
    assert 'timeout' in str(tray.warnings[0])


def test_exit_asks_before_interrupting_jobs(tray, monkeypatch):
    update = {**RUNNING_UPDATE, 'status': {**RUNNING_UPDATE['status'], 'active_jobs': ['download']}}
    tray.on_service_update(update)
    monkeypatch.setattr(tray.module.QMessageBox, 'question', lambda *args: QMessageBox.No)

    tray.exit_with_confirmation()
    tray.stop_service()
    tray.start_or_restart()
    tray.settle()

    assert tray.fake.calls == []
    assert tray.quits == []


def test_unresponsive_service_keeps_last_jobs(tray):
    update = {**RUNNING_UPDATE, 'status': {**RUNNING_UPDATE['status'], 'active_jobs': ['download']}}
    tray.on_service_update(update)
    tray.on_service_update({'state': 'running', 'status': {}, 'error': '', 'stale': True})
    assert tray.status['active_jobs'] == ['download']


def test_start_when_stopped(tray):
    tray.on_service_update(STOPPED_UPDATE)
    tray.start_or_restart()
    tray.settle()
    assert tray.fake.calls == ['start']


# ---- 进程间通知 ----

def test_signal_reaches_listener(workdir):
    from app_signal import CONSOLE_QUIT, CONSOLE_SHOW, SignalListener, send_signal

    listener = SignalListener([CONSOLE_SHOW, CONSOLE_QUIT])
    try:
        assert listener.wait(0) is None
        send_signal(CONSOLE_QUIT)
        assert listener.wait(1000) == CONSOLE_QUIT
        assert listener.wait(0) is None, '一次通知只唤醒一次'
    finally:
        listener.close()


def test_signal_does_not_cross_directories(workdir, tmp_path_factory):
    from app_signal import TRAY_QUIT, SignalListener, send_signal

    listener = SignalListener([TRAY_QUIT])
    try:
        other = tmp_path_factory.mktemp('other')
        os.chdir(other)
        send_signal(TRAY_QUIT)
        os.chdir(workdir)
        assert listener.wait(50) is None
    finally:
        os.chdir(workdir)
        listener.close()


def test_signal_with_no_listener_is_not_kept(workdir):
    from app_signal import TRAY_QUIT, SignalListener, send_signal

    send_signal(TRAY_QUIT)
    listener = SignalListener([TRAY_QUIT])
    try:
        assert listener.wait(50) is None
    finally:
        listener.close()


def test_shutdown_everything_tells_the_console_to_close(workdir):
    from app_signal import CONSOLE_QUIT, SignalListener
    from service_client import shutdown_everything

    listener = SignalListener([CONSOLE_QUIT])
    client = FakeClient()
    try:
        assert shutdown_everything(client) == (True, '')
        assert listener.wait(100) == CONSOLE_QUIT
        assert client.calls == ['stop']
    finally:
        listener.close()


def test_quit_flag_stops_a_real_service(workdir):
    """没有托盘时 --quit 也要能停掉服务"""
    import socket

    from app_config import update_config
    from service_client import RUNNING, STOPPED, ServiceClient

    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    update_config({'webserver': {'port': port}, 'download': {'base_path': str(workdir)}})

    process = subprocess.Popen([sys.executable, MAIN, '--service'], cwd=str(workdir))
    client = ServiceClient()
    deadline = time.monotonic() + 60
    while client.probe()['state'] != RUNNING:
        assert time.monotonic() < deadline
        time.sleep(0.1)

    result = subprocess.run([sys.executable, MAIN, '--quit'], cwd=str(workdir), timeout=60)

    assert result.returncode == 0
    assert process.wait(timeout=20) == 0
    assert client.probe()['state'] == STOPPED


def test_workdir_flag_changes_directory(workdir, tmp_path_factory):
    target = tmp_path_factory.mktemp('data')
    result = subprocess.run([sys.executable, MAIN, '--quit', '--workdir', str(target)], cwd=str(workdir), timeout=60)
    assert result.returncode == 0
    assert (target / 'logs' / 'twegui-tray.log').exists()
    assert not (workdir / 'logs').exists()


def test_second_tray_exits_at_once(workdir):
    from file_lock import FileLock
    from service_client import tray_lock_path

    lock = FileLock(tray_lock_path())
    assert lock.acquire()
    try:
        started = time.monotonic()
        result = subprocess.run(
            [sys.executable, MAIN, '--tray'], cwd=str(workdir), timeout=60,
            env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'}
        )
        assert result.returncode == 0
        assert time.monotonic() - started < 30
    finally:
        lock.release()


def test_tray_process_does_not_open_the_database(workdir):
    code = f'''
import sys
sys.path[:0] = [{ROOT!r}, {os.path.join(ROOT, "src")!r}]
import tray_app
print('src.utils.globals' in sys.modules, 'src.utils.MainWindow' in sys.modules, 'webserver' in sys.modules, 'flask' in sys.modules)
'''
    result = subprocess.run([sys.executable, '-c', code], cwd=str(workdir), capture_output=True, text=True, timeout=60,
                            env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'})
    assert result.stdout.strip() == 'False False False False', result.stderr
    assert not (workdir / 'tweets.sqlite').exists()


# ---- 登录自启 ----

class FakeRegistry:
    """不碰真实注册表"""
    HKEY_CURRENT_USER = 1
    KEY_SET_VALUE = 2
    REG_SZ = 1

    def __init__(self):
        self.values = {}

    def OpenKey(self, *_args):
        registry = self

        class Key:
            def __enter__(self):
                return registry

            def __exit__(self, *_exc):
                return False

        return Key()

    def QueryValueEx(self, _key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        return self.values[name], self.REG_SZ

    def SetValueEx(self, _key, name, _reserved, _kind, value):
        self.values[name] = value

    def DeleteValue(self, _key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        del self.values[name]


def test_tray_autostart_round_trip(workdir, monkeypatch):
    import boot_task

    registry = FakeRegistry()
    monkeypatch.setattr(boot_task, 'winreg', registry)

    assert boot_task.is_tray_autostart_enabled() is False
    boot_task.set_tray_autostart(True)
    assert boot_task.is_tray_autostart_enabled() is True
    command = registry.values['twegui-tray']
    assert '--tray' in command and '--workdir' in command and str(workdir) in command

    boot_task.set_tray_autostart(False)
    assert boot_task.is_tray_autostart_enabled() is False
    boot_task.set_tray_autostart(False)


def test_autostart_of_another_directory_is_not_reported_as_ours(workdir, monkeypatch):
    import boot_task

    registry = FakeRegistry()
    registry.values['twegui-tray'] = 'D:\\other\\twegui.exe --tray --workdir D:\\other'
    monkeypatch.setattr(boot_task, 'winreg', registry)
    assert boot_task.is_tray_autostart_enabled() is False


def test_concurrent_probe_of_tray_lock_is_safe(workdir):
    from file_lock import FileLock
    from service_client import tray_lock_path

    results = []

    def probe():
        results.append(FileLock(tray_lock_path()).is_held_elsewhere())

    threads = [threading.Thread(target=probe) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(results) == 8
