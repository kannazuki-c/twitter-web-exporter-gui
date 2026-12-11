"""后台服务：进程隔离、控制接口、两个进程共用配置和数据库、开机任务、账户目录改名"""
import configparser
import json
import os
import socket
import subprocess
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAIN = os.path.join(ROOT, 'src', 'main.py')


def free_port() -> int:
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def kill_tree(process):
    """venv 里的 python.exe 只是启动器，真正的解释器是它的子进程"""
    subprocess.run(['taskkill', '/F', '/T', '/PID', str(process.pid)], capture_output=True)
    process.wait(timeout=20)


def run_python(code: str, cwd, *args) -> subprocess.CompletedProcess:
    prelude = f'import sys\nsys.path[:0] = [{ROOT!r}, {os.path.join(ROOT, "src")!r}]\n'
    return subprocess.run(
        [sys.executable, '-c', prelude + code, *args], cwd=str(cwd), capture_output=True, text=True,
        encoding='utf-8', errors='replace', timeout=120
    )


# ---- 文件锁 ----

def test_file_lock_is_exclusive_and_released(workdir):
    from file_lock import FileLock

    first = FileLock('x.lock')
    second = FileLock('x.lock')
    assert first.acquire()
    assert not second.acquire(timeout=0.1)
    assert second.is_held_elsewhere()
    first.release()
    assert second.acquire()
    second.release()
    assert not first.is_held_elsewhere()


def test_file_lock_is_released_when_process_is_killed(workdir):
    from file_lock import FileLock

    code = ('from file_lock import FileLock\nimport time\n'
            'lock = FileLock("x.lock")\nassert lock.acquire()\nprint("locked", flush=True)\ntime.sleep(60)\n')
    process = subprocess.Popen(
        [sys.executable, '-c', f'import sys\nsys.path.insert(0, {os.path.join(ROOT, "src")!r})\n' + code],
        cwd=str(workdir), stdout=subprocess.PIPE, text=True
    )
    assert process.stdout.readline().strip() == 'locked'
    assert FileLock('x.lock').is_held_elsewhere()
    kill_tree(process)
    wait_for(lambda: not FileLock('x.lock').is_held_elsewhere(), timeout=10)


# ---- 配置 ----

def test_unreadable_config_is_not_replaced_by_defaults(workdir, monkeypatch):
    """另一个进程替换文件的瞬间读取失败时，不能当成空配置再把默认值写回去"""
    import app_config

    app_config.update_config({'webserver': {'port': '6123'}})
    real_open = open

    def denied(path, *args, **kwargs):
        if str(path).endswith('twegui_conf.ini'):
            raise PermissionError(13, 'in use')
        return real_open(path, *args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(app_config, '_IO_RETRIES', 2)
        patched.setattr(app_config, '_IO_RETRY_DELAY', 0)
        patched.setattr('builtins.open', denied)
        with pytest.raises(OSError):
            app_config.load_config()

    parser = configparser.ConfigParser()
    parser.read('twegui_conf.ini', encoding='utf-8')
    assert parser.get('webserver', 'port') == '6123'


def test_read_retries_while_file_is_being_replaced(workdir, monkeypatch):
    import app_config

    app_config.update_config({'webserver': {'port': '6124'}})
    monkeypatch.setattr(app_config, '_IO_RETRY_DELAY', 0)
    real_open = open
    failures = iter([PermissionError(13, 'in use'), PermissionError(13, 'in use')])

    def flaky(path, *args, **kwargs):
        if str(path).endswith('twegui_conf.ini'):
            error = next(failures, None)
            if error:
                raise error
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr('builtins.open', flaky)
    assert app_config.load_config().get('webserver', 'port') == '6124'


def test_concurrent_writers_in_different_processes_lose_nothing(workdir):
    code = '''
from app_config import update_config
name = sys.argv[1]
for i in range(25):
    update_config({'stress': {f'{name}_{i}': str(i)}})
'''
    prelude = f'import sys\nsys.path[:0] = [{ROOT!r}, {os.path.join(ROOT, "src")!r}]\n'
    processes = [
        subprocess.Popen([sys.executable, '-c', prelude + code, f'w{n}'], cwd=str(workdir), stderr=subprocess.PIPE, text=True)
        for n in range(4)
    ]
    for process in processes:
        _out, err = process.communicate(timeout=120)
        assert process.returncode == 0, err

    parser = configparser.ConfigParser()
    parser.read('twegui_conf.ini', encoding='utf-8')
    assert len(parser.options('stress')) == 100


# ---- 数据库：两个进程共用 ----

def test_author_cache_sees_writes_from_another_connection(db_pair):
    from database import TweetDatabase

    db, _deleted_db = db_pair
    db.insert_multiple([{'id': '1', 'name': '甲', 'screen_name': 'a', 'user_id': 'u1'}])
    assert db.list_authors()[1] == 1

    other_process = TweetDatabase('tweets.sqlite')
    other_process.insert_multiple([{'id': '2', 'name': '乙', 'screen_name': 'b', 'user_id': 'u2'}])
    other_process.close()

    assert db.list_authors()[1] == 2


def test_local_write_bumps_version_once(db_pair):
    db, _deleted_db = db_pair
    db.insert_multiple([{'id': '1', 'full_text': 'x'}])
    version = db.version
    db.insert_multiple([{'id': '2', 'full_text': 'y'}])
    assert db.version == version + 1
    assert db.version == version + 1


def test_two_processes_can_open_an_old_database_at_once(workdir, db_pair):
    """服务和窗口同时打开待升级的库：后到的等待，迁移只做一次，谁都不报错"""
    db, deleted_db = db_pair
    db.insert_multiple([{'id': str(i), 'full_text': f'第 {i} 条'} for i in range(200)])
    db.close()
    deleted_db.close()

    import sqlite3
    conn = sqlite3.connect('tweets.sqlite')
    conn.execute('PRAGMA user_version = 1')
    conn.execute('DROP TRIGGER IF EXISTS tweets_fts_ai')
    for table in ('tweet_tags', 'tags'):
        conn.execute(f'DROP TABLE IF EXISTS {table}')
    conn.commit()
    conn.close()

    code = '''
from database import TweetDatabase
db = TweetDatabase('tweets.sqlite')
print(db.count())
'''
    prelude = f'import sys\nsys.path[:0] = [{ROOT!r}, {os.path.join(ROOT, "src")!r}]\n'
    processes = [
        subprocess.Popen([sys.executable, '-c', prelude + code], cwd=str(workdir), stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace')
        for _ in range(3)
    ]
    for process in processes:
        out, err = process.communicate(timeout=120)
        assert process.returncode == 0, err
        assert out.strip() == '200'


# ---- 服务进程 ----

def test_service_path_does_not_load_qt(workdir):
    result = run_python('''
import service_host, webserver, aria2_manager, boot_task, service_client
import src.utils.globals, src.utils.BackupManager, src.utils.RestorePointManager
from services import backup_service, download_service
print([m for m in sys.modules if m.split('.')[0] in ('PySide6', 'shiboken6')])
''', workdir)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == '[]'


def wait_for(predicate, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.1)
    pytest.fail('等待超时')


@pytest.fixture
def service(workdir):
    """在临时目录里运行一个真实的后台服务进程"""
    from app_config import update_config
    from service_client import RUNNING, ServiceClient

    port = free_port()
    update_config({
        'webserver': {'port': port, 'allow_delete': False},
        'download': {'base_path': str(workdir / 'downloads')},
    })
    (workdir / 'downloads').mkdir()
    process = subprocess.Popen([sys.executable, MAIN, '--service'], cwd=str(workdir))
    client = ServiceClient()
    client.port = port
    client.process = process
    wait_for(lambda: client.probe()['state'] == RUNNING)
    yield client
    if process.poll() is None:
        client.stop(timeout=20)
    if process.poll() is None:
        kill_tree(process)


def test_status_reports_service_details(service):
    update = service.probe()
    status = update['status']
    assert status['pid'] > 0
    assert status['memory_mb'] > 0
    assert str(service.port) in status['url']
    assert status['active_jobs'] == []
    assert 'state' in status['thumbnail']


def test_web_pages_are_served(service):
    import urllib.request

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(f'http://127.0.0.1:{service.port}/', timeout=5) as response:
        assert response.status == 200


def test_control_endpoints_need_the_token(service):
    import urllib.error
    import urllib.request

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for headers in ({}, {'X-Twegui-Internal-Request': '1'},
                    {'X-Twegui-Internal-Request': '1', 'X-Twegui-Service-Token': 'wrong'}):
        request = urllib.request.Request(
            f'http://127.0.0.1:{service.port}/api/service/stop', data=b'', headers=headers, method='POST'
        )
        with pytest.raises(urllib.error.HTTPError) as error:
            opener.open(request, timeout=5)
        assert error.value.code in (403, 404)
    assert service.is_alive()


def test_slow_response_keeps_the_running_state(service, monkeypatch):
    """一次超时不能被当成“启动中”：停止前的任务确认依赖这个状态"""
    from service_client import RUNNING

    monkeypatch.setattr(service, 'request', lambda *args, **kwargs: (False, {'error': 'timed out'}))
    update = service.probe()
    assert update['state'] == RUNNING
    assert update['stale'] is True


def test_web_restart_button_relaunches_the_process(service):
    """原地重建失败时进程还拿着锁，窗口就控制不了它了，所以服务里按进程重启"""
    from service_client import RUNNING

    first_pid = service.probe()['status']['pid']
    ok, data = service.request('/api/restart', method='POST', timeout=5)
    assert ok and data['relaunching'] is True
    assert service.process.wait(timeout=30) == 0

    wait_for(lambda: service.probe()['state'] == RUNNING and service.probe()['status']['pid'] != first_pid)
    service.stop(timeout=20)


def test_stop_kills_a_service_that_never_answers(workdir):
    """服务卡在启动阶段时端口还没写入，只能按 PID 结束"""
    from service_client import STARTING, STOPPED, ServiceClient

    code = '''
import os, time
from file_lock import FileLock
from service_client import lock_file_path, write_state
lock = FileLock(lock_file_path())
assert lock.acquire()
write_state({'state': 'starting', 'pid': os.getpid()})
print('ready', flush=True)
time.sleep(60)
'''
    process = subprocess.Popen(
        [sys.executable, '-c', f'import sys\nsys.path.insert(0, {os.path.join(ROOT, "src")!r})\n' + code],
        cwd=str(workdir), stdout=subprocess.PIPE, text=True
    )
    try:
        assert process.stdout.readline().strip() == 'ready'
        client = ServiceClient()
        assert client.probe()['state'] == STARTING

        ok, error = client.stop()

        assert ok, error
        assert client.probe()['state'] == STOPPED
    finally:
        kill_tree(process)


def test_start_falls_back_when_the_task_does_not_start_the_service(workdir, monkeypatch):
    """任务接受了请求却跑不起来，比如账户密码改过"""
    import service_client

    client = service_client.ServiceClient()
    spawned = []
    alive = iter([False, False, True])
    monkeypatch.setattr('boot_task.run_boot_task', lambda: True)
    monkeypatch.setattr(service_client, 'spawn_service', lambda: spawned.append(1))
    monkeypatch.setattr(service_client, '_TASK_START_TIMEOUT_SECONDS', -1)
    monkeypatch.setattr(client, 'is_alive', lambda: next(alive))

    ok, error = client.start()

    assert ok, error
    assert spawned == [1]


def test_second_service_in_same_directory_refuses_to_start(service, workdir):
    import service_host

    original_timeout = service_host._LOCK_TIMEOUT_SECONDS
    result = run_python(f'''
import service_host
service_host._LOCK_TIMEOUT_SECONDS = 0.2
sys.exit(service_host.run_service())
''', workdir)
    assert result.returncode == service_host.EXIT_ALREADY_RUNNING
    assert original_timeout == service_host._LOCK_TIMEOUT_SECONDS
    assert service.is_alive()


def test_reload_applies_changed_settings(service):
    from app_config import update_config

    assert service.request('/api/config')[1]['allow_delete'] is False
    update_config({'webserver': {'allow_delete': True}})
    ok, _data = service.reload()
    assert ok
    assert service.request('/api/config')[1]['allow_delete'] is True


def test_writes_from_the_desktop_process_reach_the_web_service(service):
    from database import TweetDatabase

    desktop_db = TweetDatabase('tweets.sqlite')
    desktop_db.insert_multiple([{'id': '77', 'full_text': '桌面端导入', 'name': '甲', 'screen_name': 'a', 'user_id': 'u'}])
    desktop_db.close()

    ok, data = service.request('/api/tweets?page=1&per_page=10')
    assert ok
    assert data['total'] == 1


def test_stop_ends_the_process_and_cleans_up(service):
    from service_client import STOPPED, read_state

    ok, error = service.stop()

    assert ok, error
    assert service.process.wait(timeout=20) == 0
    assert service.probe()['state'] == STOPPED
    assert read_state() == {}


def test_killed_service_is_detected_and_can_start_again(service, monkeypatch):
    """进程崩溃后不留下需要手动清理的状态"""
    from service_client import RUNNING, STOPPED

    old_pid = service.probe()['status']['pid']
    kill_tree(service.process)
    wait_for(lambda: service.probe()['state'] == STOPPED, timeout=10)

    monkeypatch.setattr('boot_task.run_boot_task', lambda: False)
    ok, error = service.start()
    assert ok, error
    wait_for(lambda: service.probe()['state'] == RUNNING)
    assert service.probe()['status']['pid'] != old_pid
    assert service.stop(timeout=20)[0]


def test_port_in_use_is_reported_to_the_desktop(workdir):
    from app_config import update_config
    from service_client import STOPPED, ServiceClient

    with socket.socket() as blocker:
        blocker.bind(('0.0.0.0', 0))
        blocker.listen(1)
        update_config({'webserver': {'port': blocker.getsockname()[1]}})
        process = subprocess.Popen([sys.executable, MAIN, '--service'], cwd=str(workdir))
        assert process.wait(timeout=60) == 1

    update = ServiceClient().probe()
    assert update['state'] == STOPPED
    assert update['error']


def test_restart_app_relaunches_the_service(service):
    from service_client import RUNNING

    first_pid = service.process.pid
    ok, _data = service.request('/api/restart_app', method='POST', timeout=5)
    assert ok
    assert service.process.wait(timeout=30) == 0

    wait_for(lambda: service.probe()['state'] == RUNNING)
    new_pid = service.probe()['status']['pid']
    assert new_pid != first_pid
    service.stop(timeout=20)


def test_active_jobs_are_reported(make_server, monkeypatch):
    from routes.service import _active_jobs

    srv = make_server()
    assert _active_jobs(srv.jobs) == []
    srv.downloads.job.begin('downloading', total=1)
    assert _active_jobs(srv.jobs) == ['download']


# ---- 开机任务 ----

TASK_XML = '''<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Principals><Principal id="Author"><UserId>S-1-5-21-1</UserId><LogonType>Password</LogonType></Principal></Principals>
  <Actions Context="Author"><Exec>
    <Command>D:\\twegui\\twegui.exe</Command><Arguments>--service</Arguments><WorkingDirectory>D:\\twegui</WorkingDirectory>
  </Exec></Actions>
</Task>'''


def test_parse_task_xml():
    from boot_task import parse_task_xml

    task = parse_task_xml(TASK_XML)
    assert task['command'] == 'D:\\twegui\\twegui.exe'
    assert task['arguments'] == '--service'
    assert task['working_dir'] == 'D:\\twegui'
    assert task['logon_type'] == 'Password'


def test_task_of_another_directory_is_not_used(workdir, monkeypatch):
    import boot_task

    calls = []
    monkeypatch.setattr(boot_task, 'query_boot_task', lambda: {'working_dir': 'D:\\twegui'})
    monkeypatch.setattr(boot_task, '_schtasks', lambda *args, **kwargs: calls.append(args))
    assert boot_task.run_boot_task() is False
    assert calls == []


def test_task_of_this_directory_is_run(workdir, monkeypatch):
    import boot_task

    calls = []

    def fake(*args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, b'', b'')

    monkeypatch.setattr(boot_task, 'query_boot_task', lambda: {'working_dir': str(workdir).upper()})
    monkeypatch.setattr(boot_task, '_schtasks', fake)
    assert boot_task.run_boot_task() is True
    assert calls == [('/run', '/tn', 'twegui')]


def test_powershell_scripts_have_a_bom():
    """PowerShell 5.1 没有 BOM 时按系统代码页解析，含中文的脚本在中文系统上会语法错误"""
    with open(os.path.join(ROOT, 'scripts', 'boot_task.ps1'), 'rb') as f:
        assert f.read(3) == b'\xef\xbb\xbf'


def test_install_script_builds_the_expected_task(workdir):
    script = os.path.join(ROOT, 'scripts', 'boot_task.ps1')
    result = subprocess.run(
        ['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', script,
         '-Exe', 'C:\\Program Files\\twegui\\twegui.exe', '-Arguments', "'D:\\a b\\main.py' --service",
         '-WorkDir', str(workdir), '-Account', 'PC\\me', '-DryRun'],
        capture_output=True, timeout=60
    )
    output = result.stdout.decode('mbcs', 'replace')
    assert result.returncode == 0, output + result.stderr.decode('mbcs', 'replace')
    assert 'PC\\me' in output
    assert 'C:\\Program Files\\twegui\\twegui.exe "D:\\a b\\main.py" --service' in output
    assert str(workdir) in output
    assert 'PT30S' in output


def test_script_arguments_survive_spaces(workdir, monkeypatch):
    import boot_task

    monkeypatch.setattr(boot_task, 'service_command', lambda: ['C:\\a b\\twegui.exe', '--service'])
    arguments = boot_task.build_script_arguments('Install')
    assert '-Exe "C:\\a b\\twegui.exe"' in arguments
    assert '-Arguments "--service"' in arguments
    assert f'-WorkDir "{os.getcwd()}"' in arguments
    assert 'password' not in arguments.lower()


# ---- 桌面窗口 ----

class FakeClient:
    def __init__(self):
        self.calls = []
        self.update = {'state': 'stopped', 'status': {}, 'error': ''}
        self.start_result = (True, '')

    def probe(self):
        return self.update

    def start(self):
        self.calls.append('start')
        return self.start_result

    def stop(self):
        self.calls.append('stop')
        return True, ''

    def restart(self):
        self.calls.append('restart')
        return True, ''

    def reload(self):
        self.calls.append('reload')
        return True, {}

    def refresh_media_index(self):
        self.calls.append('refresh')
        return True, {}

    def request(self, endpoint, **kwargs):
        self.calls.append(endpoint)
        return True, {}


RUNNING_UPDATE = {'state': 'running', 'error': '', 'status': {
    'pid': 4321, 'memory_mb': 150, 'started_at': time.time() - 3700, 'url': 'http://192.168.1.100:5001',
    'aria2': True, 'active_jobs': [],
    'thumbnail': {'state': 'completed', 'total': 10, 'completed': 10, 'failed': 0, 'processing': 0, 'queued': 0},
}}


@pytest.fixture
def window(db_pair, monkeypatch):
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    import src.utils.MainWindow as module

    db, deleted_db = db_pair
    monkeypatch.setattr(module.globals_module, 'db', db)
    monkeypatch.setattr(module.globals_module, 'ddb', deleted_db)
    fake = FakeClient()
    monkeypatch.setattr(module, 'ServiceClient', lambda: fake)
    monkeypatch.setattr(module.QTimer, 'singleShot', lambda *_args: None)
    warnings = []
    monkeypatch.setattr(module.QMessageBox, 'warning', lambda *args: warnings.append(args))

    main_window = module.MainWindow()
    main_window.fake = fake
    main_window.warnings = warnings
    main_window.module = module
    # 测试里手动喂状态
    main_window._service_monitor.requestInterruption()
    main_window._service_monitor.wait(3000)
    media_checks = []
    monkeypatch.setattr(main_window, 'check_undownloaded_media', lambda: media_checks.append(1))
    main_window.media_checks = media_checks

    def settle():
        deadline = time.monotonic() + 10
        while main_window._service_actions and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        app.processEvents()

    main_window.settle = settle
    yield main_window
    settle()
    main_window.close()


def test_window_shows_running_service(window):
    window.on_service_update(RUNNING_UPDATE)

    assert window.web_url_label.text() == 'http://192.168.1.100:5001'
    assert 'PID 4321' in window.service_detail_label.text()
    assert '150' in window.service_detail_label.text()
    assert window.aria2_status_label.styleSheet() == 'color: green;'
    assert window.restart_web_btn.isHidden() is False
    assert window.db_select_button.isEnabled() is False
    assert window.media_checks == [1]

    window.on_service_update(RUNNING_UPDATE)
    assert window.media_checks == [1], '状态没变时不用重复检查'


def test_closing_the_window_leaves_the_service_running(window):
    window.on_service_update(RUNNING_UPDATE)
    window.close()
    assert 'stop' not in window.fake.calls


def test_stop_returns_to_stopped_state(window):
    window.on_service_update(RUNNING_UPDATE)
    window.toggle_web_server()
    assert window.web_server_btn.isEnabled() is False
    window.settle()
    assert window.fake.calls == ['stop']

    window.on_service_update({'state': 'stopped', 'status': {}, 'error': ''})
    assert window.web_status_label.text() == window.module.t('web_server_status_off')
    assert window.web_server_btn.isEnabled() is True
    assert window.db_select_button.isEnabled() is True
    assert window.thumbnail_task_group.isHidden()
    assert window.warnings == []


def test_stop_asks_before_interrupting_jobs(window, monkeypatch):
    busy = json.loads(json.dumps(RUNNING_UPDATE))
    busy['status']['active_jobs'] = ['download']
    window.on_service_update(busy)
    monkeypatch.setattr(window.module.QMessageBox, 'question', lambda *args: window.module.QMessageBox.No)

    window.toggle_web_server()
    window.restart_web_server()
    window.settle()

    assert window.fake.calls == []


def test_start_failure_after_launch_is_reported_once(window):
    window.start_service()
    window.settle()
    assert window.fake.calls == ['start']

    window.on_service_update({'state': 'starting', 'status': {}, 'error': ''})
    window.on_service_update({'state': 'stopped', 'status': {}, 'error': '端口被占用'})
    window.on_service_update({'state': 'stopped', 'status': {}, 'error': '端口被占用'})

    assert len(window.warnings) == 1
    assert '端口被占用' in str(window.warnings[0])


def test_start_failure_before_launch_is_reported(window):
    window.fake.start_result = (False, '找不到程序')
    window.start_service()
    window.settle()
    assert '找不到程序' in str(window.warnings[0])
    assert window.web_server_btn.isEnabled() is True


def test_service_started_elsewhere_is_picked_up(window):
    """开机任务启动的服务：窗口打开时就显示运行中，不需要操作"""
    window.on_service_update({'state': 'starting', 'status': {}, 'error': ''})
    assert window.web_status_label.text() == window.module.t('web_server_building_cache')
    window.on_service_update(RUNNING_UPDATE)
    assert window.web_status_label.text() == window.module.t('web_server_status_on')


def test_settings_changes_are_pushed_to_the_service(window):
    window.allow_delete_checkbox.setChecked(not window.allow_delete_checkbox.isChecked())
    window.settle()
    assert window.fake.calls == ['reload']


def test_restore_is_blocked_while_service_runs(window):
    window.on_service_update({'state': 'starting', 'status': {}, 'error': ''})
    window.restore_from_point()
    assert len(window.warnings) == 1


class AcceptedRestoreList:
    def __init__(self, _parent):
        pass

    def exec(self):
        from PySide6.QtWidgets import QDialog
        return QDialog.Accepted

    def get_selected_point(self):
        return {'folder_path': 'point'}


def test_restore_is_refused_if_the_service_started_meanwhile(window, monkeypatch):
    """窗口以为服务没运行，但列表打开期间开机任务把它拉起来了"""
    from file_lock import FileLock
    from service_client import lock_file_path

    calls = []
    monkeypatch.setattr(window.module, 'RestorePointListDialog', AcceptedRestoreList)
    monkeypatch.setattr(window.restore_point_manager, 'restore_from_point', lambda *args: calls.append(args))

    service_lock = FileLock(lock_file_path())
    assert service_lock.acquire()
    try:
        window.restore_from_point()
    finally:
        service_lock.release()

    assert calls == []
    assert len(window.warnings) == 1


def test_service_cannot_start_during_a_restore(window, monkeypatch):
    from file_lock import FileLock
    from service_client import lock_file_path

    seen = []

    def restore(*_args):
        seen.append(FileLock(lock_file_path()).is_held_elsewhere())
        return True, 'point'

    monkeypatch.setattr(window.module, 'RestorePointListDialog', AcceptedRestoreList)
    monkeypatch.setattr(window.restore_point_manager, 'restore_from_point', restore)
    monkeypatch.setattr(window.module.QMessageBox, 'information', lambda *args: None)

    window.restore_from_point()

    assert seen == [True]
    assert not FileLock(lock_file_path()).is_held_elsewhere()


def test_unresponsive_service_keeps_last_details(window):
    window.on_service_update(RUNNING_UPDATE)
    busy = json.loads(json.dumps(RUNNING_UPDATE))
    busy['status']['active_jobs'] = ['download']
    window.on_service_update(busy)

    window.on_service_update({'state': 'running', 'status': {}, 'error': '', 'stale': True})

    assert window._service_status['active_jobs'] == ['download']
    assert window.module.t('service_unresponsive') in window.service_detail_label.text()
    assert window.media_checks == [1], '状态抖动不能重复触发检查'


def test_media_check_does_not_replace_a_running_thread(window, monkeypatch):
    """替换还在运行的 QThread 会让进程崩溃"""
    class Running:
        def isRunning(self):
            return True

    original = type(window).check_undownloaded_media
    created = []
    monkeypatch.setattr(window.module, 'MediaDownloadCheckThread', lambda *args: created.append(args))
    window.module.globals_module.db.insert_multiple([{'id': '1', 'full_text': 'x'}])
    window._media_check_thread = Running()

    original(window)

    assert created == []
    window._media_check_thread = None
