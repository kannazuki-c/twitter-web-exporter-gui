"""真实 HTTP 服务器：启动、端口占用、事件流连接时停止、重启"""
import json
import socket
import sys
import threading
import time
import types
import urllib.request

import pytest

import webserver


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def _get(port: int, path: str):
    with urllib.request.urlopen(f'http://127.0.0.1:{port}{path}', timeout=5) as response:
        return json.loads(response.read())


@pytest.fixture
def running(db_pair, workdir):
    db, deleted_db = db_pair
    port = _free_port()
    (workdir / 'downloads').mkdir()
    ok, result = webserver.start_web_server(db, str(workdir / 'downloads'), port, deleted_db=deleted_db)
    assert ok, result
    yield port
    webserver.stop_web_server()


def test_start_and_stop(running):
    assert webserver.is_server_running()
    assert _get(running, '/api/tweets')['total'] == 0
    assert str(running) in webserver.get_server_url()

    webserver.stop_web_server()

    assert not webserver.is_server_running()
    assert webserver.get_server_url() == ''
    assert not webserver.is_cache_ready()


def test_second_start_is_rejected(running, db_pair, workdir):
    ok, message = webserver.start_web_server(db_pair[0], str(workdir / 'downloads'), _free_port())
    assert not ok and '已在运行' in message


def test_port_in_use_reports_failure(db_pair, workdir):
    with socket.socket() as sock:
        sock.bind(('0.0.0.0', 0))
        sock.listen(1)
        port = sock.getsockname()[1]

        ok, message = webserver.start_web_server(db_pair[0], str(workdir), port, deleted_db=db_pair[1])

    assert not ok and str(port) in message
    assert not webserver.is_server_running()


def test_port_is_released_after_stop(db_pair, workdir):
    port = _free_port()
    (workdir / 'media').mkdir()
    for _ in range(2):
        ok, result = webserver.start_web_server(db_pair[0], str(workdir / 'media'), port, deleted_db=db_pair[1])
        assert ok, result
        webserver.stop_web_server()


def test_stop_does_not_hang_with_open_event_stream(running):
    response = urllib.request.urlopen(f'http://127.0.0.1:{running}/api/events', timeout=5)
    assert b'retry' in response.readline()

    finished = threading.Event()

    def stop():
        webserver.stop_web_server()
        finished.set()

    threading.Thread(target=stop, daemon=True).start()
    assert finished.wait(10), '有事件流连接时停止服务被卡住'
    response.close()


def test_event_stream_over_http_receives_updates(running):
    server = webserver._web_server
    response = urllib.request.urlopen(f'http://127.0.0.1:{running}/api/events', timeout=5)

    def next_event():
        while True:
            line = response.readline().decode('utf-8')
            if line.startswith('data: '):
                return json.loads(line[6:])

    kinds = {next_event()['kind'] for _ in range(4)}
    assert 'download' in kinds

    server.downloads.job.update(state='downloading', total=3)
    while True:
        event = next_event()
        if event['kind'] == 'download':
            break
    assert event['status']['state'] == 'downloading'
    response.close()


def test_restart_applies_new_config(running, db_pair, workdir, monkeypatch):
    from downloader import update_config

    new_port = _free_port()
    update_config({
        'download': {'base_path': str(workdir / 'downloads')},
        'webserver': {'port': new_port},
    })
    fake_globals = types.ModuleType('src.utils.globals')
    fake_globals.db, fake_globals.ddb = db_pair
    monkeypatch.setitem(sys.modules, 'src.utils.globals', fake_globals)
    import src.utils
    monkeypatch.setattr(src.utils, 'globals', fake_globals, raising=False)

    # 真实场景：重启由一个请求触发，请求线程要把服务器自己停掉再启动
    request = urllib.request.Request(
        f'http://127.0.0.1:{running}/api/restart', method='POST', headers={'X-Requested-With': 'test'}
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        body = json.loads(response.read())

    assert body['success'] and str(new_port) in body['url']
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            assert _get(new_port, '/api/tweets')['total'] == 0
            break
        except OSError:
            time.sleep(0.05)
    else:
        pytest.fail('重启后新端口无响应')
