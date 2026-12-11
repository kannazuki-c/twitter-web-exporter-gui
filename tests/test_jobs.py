"""JobManager、事件流和各任务的状态上报"""
import json
import threading
import time

import pytest

from services.jobs import JobManager


def _wait_until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def test_begin_resets_progress_and_increments_id():
    job = JobManager().job('x')
    first = job.begin('running', total=5)
    job.update(completed=3, failed=1, message='m')
    job.request_cancel()

    second = job.begin('running', total=2)

    assert second == first + 1
    snapshot = job.snapshot()
    assert snapshot['completed'] == 0 and snapshot['failed'] == 0 and snapshot['total'] == 2
    assert snapshot['message'] == '' and not job.cancelled


def test_finish_records_time_and_message():
    job = JobManager().job('x')
    job.begin()
    job.finish('error', message='boom')
    snapshot = job.snapshot()
    assert snapshot['state'] == 'error' and snapshot['message'] == 'boom' and snapshot['finished_at'] > 0


def test_job_is_singleton_per_kind():
    jobs = JobManager()
    assert jobs.job('a') is jobs.job('a')
    assert jobs.job('a') is not jobs.job('b')


def test_submit_marks_job_failed_on_exception():
    jobs = JobManager()
    job = jobs.job('x')
    job.begin()

    def boom():
        raise RuntimeError('失败原因')

    jobs.submit(job, boom).join()

    assert job.state == 'error' and job.message == '失败原因'


def test_submit_uses_daemon_threads():
    """备份可能运行数小时，工作线程不能阻塞程序退出"""
    release = threading.Event()
    thread = JobManager().submit(None, release.wait)
    assert thread.daemon
    release.set()


def test_wait_for_changes_reports_only_new_changes():
    jobs = JobManager()
    jobs.register('a', dict)
    jobs.register('b', dict)
    seen = {'a': -1, 'b': -1}
    assert sorted(jobs.wait_for_changes(seen, timeout=0)) == ['a', 'b']
    assert jobs.wait_for_changes(seen, timeout=0) == []

    jobs.notify('b')
    assert jobs.wait_for_changes(seen, timeout=0) == ['b']


def test_wait_for_changes_wakes_on_notify():
    jobs = JobManager()
    jobs.register('a', dict)
    seen = {'a': 0}
    threading.Timer(0.05, jobs.notify, args=('a',)).start()

    started = time.monotonic()
    assert jobs.wait_for_changes(seen, timeout=5) == ['a']
    assert time.monotonic() - started < 2


def test_close_wakes_waiters():
    jobs = JobManager()
    jobs.register('a', dict)
    threading.Timer(0.05, jobs.close).start()
    started = time.monotonic()
    assert jobs.wait_for_changes({'a': 0}, timeout=5) == []
    assert time.monotonic() - started < 2


def test_rapid_notifications_do_not_queue_up():
    """高频变化只增加版本号，不会积压消息"""
    jobs = JobManager()
    state = {'n': 0}
    jobs.register('a', lambda: dict(state))
    seen = {'a': 0}
    for i in range(1000):
        state['n'] = i
        jobs.notify('a')

    assert jobs.wait_for_changes(seen, timeout=0) == ['a']
    assert jobs.wait_for_changes(seen, timeout=0) == []
    assert jobs.status('a') == {'n': 999}


def _read_events(response, count):
    """从 SSE 响应里读取 count 个 job 事件"""
    events = []
    buffer = ''
    for chunk in response.response:
        buffer += chunk.decode('utf-8') if isinstance(chunk, bytes) else chunk
        while '\n\n' in buffer:
            message, buffer = buffer.split('\n\n', 1)
            if message.startswith('event: job'):
                events.append(json.loads(message.split('data: ', 1)[1]))
        if len(events) >= count:
            break
    return events


def test_event_stream_sends_all_statuses_on_connect(make_server, client_for):
    srv = make_server()
    response = client_for(srv).raw.get('/api/events', buffered=False)
    assert response.mimetype == 'text/event-stream'

    events = _read_events(response, 4)

    assert {event['kind'] for event in events} == {'thumbnail', 'integrity', 'download', 'backup'}
    download = next(event for event in events if event['kind'] == 'download')
    assert download['status'] == client_for(srv).get('/api/download/status').get_json()
    response.close()


def test_event_stream_pushes_changes(make_server, client_for):
    srv = make_server()
    response = client_for(srv).raw.get('/api/events', buffered=False)
    _read_events(response, 4)

    threading.Timer(0.05, lambda: srv.downloads.job.update(state='downloading', total=7)).start()
    events = _read_events(response, 1)

    assert events[0]['kind'] == 'download'
    assert events[0]['status']['state'] == 'downloading' and events[0]['status']['total'] == 7
    response.close()


def test_integrity_job_reports_through_status(make_server, client_for, workdir):
    srv = make_server()
    (workdir / 'downloads' / 'ok.jpg').write_bytes(b'\xff\xd8\xff' + b'x' * 32)
    (workdir / 'downloads' / 'empty.jpg').write_bytes(b'')
    client = client_for(srv)

    assert client.post('/api/media_integrity/start', json={'mode': 'quick'}).status_code == 200
    assert _wait_until(lambda: client.get('/api/media_integrity/status').get_json()['state'] == 'completed')

    status = client.get('/api/media_integrity/status').get_json()
    assert status['total'] == 2 and status['checked'] == 2 and status['failed'] == 1
    assert status['items'][0]['reason'] == 'empty_file'


def test_integrity_rejects_bad_mode_and_parallel_runs(make_server, client_for):
    srv = make_server()
    client = client_for(srv)
    assert client.post('/api/media_integrity/start', json={'mode': 'x'}).status_code == 400

    srv.integrity.job.begin('running')
    assert client.post('/api/media_integrity/start', json={'mode': 'quick'}).status_code == 409


def test_integrity_delete_stays_inside_media_dir(make_server, client_for, workdir):
    srv = make_server()
    outside = workdir / 'outside.jpg'
    outside.write_bytes(b'x')
    (workdir / 'downloads' / 'bad.jpg').write_bytes(b'')
    client = client_for(srv)

    result = client.post('/api/media_integrity/delete', json={'paths': ['../outside.jpg', 'bad.jpg']}).get_json()

    assert outside.exists()
    assert not (workdir / 'downloads' / 'bad.jpg').exists()
    assert result['deleted'] == 1 and result['failed_deletes'][0]['error_code'] == 'invalid_path'


class FakeDownload:
    def __init__(self, gid, path):
        self.gid = gid
        self.status = 'complete'
        self.error_message = ''
        self.files = []
        self.path = path


class FakeAria2:
    """把任务当场“下载”完成的 aria2 替身"""
    api = object()

    def __init__(self):
        self.downloads = {}

    def add_download(self, url, download_dir, file_name, record_id=''):
        import os

        path = os.path.join(download_dir, file_name)
        with open(path, 'wb') as f:
            f.write(b'x' * 4096)
        gid = f'g{len(self.downloads)}'
        self.downloads[gid] = FakeDownload(gid, path)
        return self.downloads[gid]

    def get_download(self, gid):
        return self.downloads.get(gid)


def test_download_job_runs_to_completion(make_server, client_for, db_pair, records, monkeypatch, workdir):
    import aria2_manager
    from app_config import update_config
    from tweet_utils import iter_tweet_media

    db, _ = db_pair
    photo_only = [r for r in records if list(iter_tweet_media(r)) and
                  all(ref.type == 'photo' for ref in iter_tweet_media(r))]
    db.insert_multiple(photo_only)
    srv = make_server()
    monkeypatch.setattr(aria2_manager, 'init_global_aria2_manager', FakeAria2)
    update_config({'download': {'base_path': str(workdir / 'downloads')}})
    client = client_for(srv)
    total = client.get('/api/download/tasks').get_json()['photo_count']
    assert total > 0

    result = client.post('/api/download/start', json={'batch_number': '7'}).get_json()

    assert result['success'] and result['total'] == total
    assert _wait_until(lambda: client.get('/api/download/status').get_json()['state'] == 'completed')
    status = client.get('/api/download/status').get_json()
    assert status['completed'] == total and status['failed'] == 0 and status['enqueue_done']
    assert client.get('/api/download/tasks').get_json()['photo_count'] == 0


def test_download_cannot_start_twice(make_server, client_for, db_pair, records, monkeypatch):
    import aria2_manager

    db_pair[0].insert_multiple(records)
    srv = make_server()
    monkeypatch.setattr(aria2_manager, 'init_global_aria2_manager', FakeAria2)
    srv.downloads.job.begin('downloading', total=1)
    original_tasks = [{'status': 'active', 'task': {}}]
    srv.downloads._tasks = original_tasks

    response = client_for(srv).post('/api/download/start', json={'batch_number': '1'})

    assert response.status_code == 409
    assert srv.downloads._tasks is original_tasks


def test_stale_monitor_does_not_override_stop(make_server, monkeypatch):
    """监控线程正在刷新索引时用户点了停止，最终状态应该是 stopped"""
    import aria2_manager

    srv = make_server()
    monkeypatch.setattr(aria2_manager, 'shutdown_global_aria2_manager', lambda: None)
    job_id = srv.downloads.job.begin('downloading', total=1)
    srv.downloads._tasks = [{'status': 'complete', 'task': {}}]
    srv.downloads._enqueue_done = True

    original_refresh = srv.media_index.refresh

    def stop_during_refresh():
        srv.downloads.stop(message='stopped')
        original_refresh()

    monkeypatch.setattr(srv.media_index, 'refresh', stop_during_refresh)
    srv.downloads._monitor(FakeAria2(), job_id)

    assert srv.downloads.status()['state'] == 'stopped'


def test_stale_monitor_does_not_touch_new_job(make_server):
    srv = make_server()
    old_id = srv.downloads.job.begin('downloading', total=1)
    srv.downloads.job.finish('stopped')
    srv.downloads.job.begin('downloading', total=5)
    srv.downloads._tasks = [{'status': 'pending', 'task': {}}]
    srv.downloads._enqueue_done = False

    srv.downloads._monitor(FakeAria2(), old_id)
    srv.downloads._enqueue(FakeAria2(), 'base', '1', old_id)

    status = srv.downloads.status()
    assert status['state'] == 'downloading' and status['total'] == 5
    assert status['enqueue_done'] is False, '旧线程不能把新任务标记为入队完成'


def test_cancelled_backup_thread_does_not_finish_new_run(make_server):
    srv = make_server()
    old_id = srv.backup.job.begin('syncing', total=1)
    srv.backup.job.begin('syncing', total=1)

    class Manager:
        def sync_destination(self, destination, callback):
            raise AssertionError('已被取代的线程不应继续同步')

    result = type('Result', (), {'destination': type('Destination', (), {'path': 'x'})()})()
    srv.backup._run(old_id, Manager(), [result])

    assert srv.backup.job.state == 'syncing'


@pytest.mark.parametrize('batch', ['../x', 'a/b', 'a..b', ''])
def test_download_rejects_path_in_batch_number(make_server, client_for, batch):
    client = client_for(make_server())
    response = client.post('/api/download/start', json={'batch_number': batch or '../'})
    assert response.status_code == 400


def test_download_stop_marks_pending_as_failed(make_server, monkeypatch):
    import aria2_manager

    srv = make_server()
    monkeypatch.setattr(aria2_manager, 'shutdown_global_aria2_manager', lambda: None)
    srv.downloads.job.begin('downloading', total=2)
    srv.downloads._tasks = [{'status': 'pending', 'task': {}}, {'status': 'complete', 'task': {}}]

    result, status_code = srv.downloads.stop(message='stopped')

    assert status_code == 200 and result['success']
    status = srv.downloads.status()
    assert status['state'] == 'stopped' and status['completed'] == 1 and status['failed'] == 1
    assert status['failed_items'][0]['reason'] == '用户手动停止下载'


def test_backup_with_nothing_to_sync_completes(make_server, client_for):
    client = client_for(make_server())
    result = client.post('/api/backup/sync').get_json()
    assert result['success'] and result['total'] == 0
    assert client.get('/api/backup/progress').get_json()['state'] == 'completed'


def test_backup_cancel_reports_stopped(make_server, client_for):
    srv = make_server()
    client = client_for(srv)
    srv.backup.job.begin('syncing', total=2)
    assert client.post('/api/backup/cancel').get_json()['success']
    assert client.get('/api/backup/progress').get_json()['state'] == 'stopped'
    assert srv.backup.job.cancelled


def test_backup_rejects_parallel_runs(make_server, client_for):
    srv = make_server()
    srv.backup.job.begin('syncing')
    assert client_for(srv).post('/api/backup/sync').status_code == 409
