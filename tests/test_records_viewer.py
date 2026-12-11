"""数据库记录窗口：扫描结果与旧实现一致，大数据量下不再阻塞 GUI 线程"""
import os
import threading
import time

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEventLoop, Qt, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox  # noqa: E402

from services.record_scan import STATUS_DOWNLOADED, STATUS_MISSING, STATUS_NO_MEDIA, scan_records  # noqa: E402
from tweet_utils import build_media_index, is_downloaded_file, iter_tweet_media  # noqa: E402


@pytest.fixture(scope='module')
def qapp():
    return QApplication.instance() or QApplication([])


def legacy_scan(records, media_path):
    """旧版 DatabaseViewerDialog.load_data 的判定规则，逐条解析 raw_data"""
    index = build_media_index(media_path)
    photos, videos = set(), set()
    result = {}
    for record in records[::-1]:
        photo_tasks, video_tasks = [], []
        for ref in iter_tweet_media(record):
            seen = photos if ref.type == 'photo' else videos
            if ref.media_id in seen:
                continue
            seen.add(ref.media_id)
            (photo_tasks if ref.type == 'photo' else video_tasks).append(ref.to_download_task(record['id']))

        def missing(tasks):
            return [task for task in tasks if not is_downloaded_file(index.get(task['idr'], ''), task['file_type'])]

        if not photo_tasks and not video_tasks:
            status = STATUS_NO_MEDIA
        elif missing(photo_tasks + video_tasks):
            status = STATUS_MISSING
        else:
            status = STATUS_DOWNLOADED
        result[record['id']] = (status, len(photo_tasks), len(video_tasks), missing(photo_tasks), missing(video_tasks))
    return result, len(photos), len(videos)


def write_media(root, tasks):
    os.makedirs(root, exist_ok=True)
    for task in tasks:
        with open(os.path.join(root, task['file_name']), 'wb') as f:
            f.write(b'\0' * 2048)


def test_scan_matches_legacy_rules(db_pair, records, workdir):
    db, _deleted_db = db_pair
    db.insert_multiple(records)
    media_dir = str(workdir / 'downloads')

    unique = {}
    for record in records:
        for ref in iter_tweet_media(record):
            unique.setdefault(ref.media_id, ref.to_download_task(record['id']))
    tasks = [unique[key] for key in sorted(unique)]
    assert len(tasks) >= 4, '测试数据里要有媒体'
    # 只下载一半，让三种状态都出现
    write_media(media_dir, tasks[::2])

    expected, photo_total, video_total = legacy_scan(db.all(), media_dir)
    result = scan_records(db, media_dir)

    assert result.photo_total == photo_total
    assert result.video_total == video_total
    assert [row.tweet_id for row in result.rows] == [r['id'] for r in db.all()[::-1]]
    for row in result.rows:
        status, photos, videos, missing_photos, missing_videos = expected[row.tweet_id]
        assert (row.status, row.photo_count, row.video_count) == (status, photos, videos), row.tweet_id
        assert row.missing_photos == missing_photos
        assert row.missing_videos == missing_videos
    assert {STATUS_MISSING, STATUS_DOWNLOADED} <= {row.status for row in result.rows}


def test_scan_can_be_interrupted(db_pair, records, workdir):
    db, _deleted_db = db_pair
    db.insert_multiple(records)
    assert scan_records(db, str(workdir), lambda: True) is None


def test_remove_more_ids_than_sqlite_variable_limit(db_pair):
    db, _deleted_db = db_pair
    db.insert_multiple([{'id': str(i), 'full_text': 'x'} for i in range(40)])
    doc_ids = [row[0] for row in db.list_record_summaries()]
    padded = doc_ids + list(range(10_000_000, 10_040_000))
    assert db.remove(doc_ids=padded) == 40
    assert db.count() == 0


def test_user_profiles_are_deduplicated_oldest_first(db_pair):
    db, _deleted_db = db_pair
    db.insert_multiple([
        {'id': '1', 'user_id': 'u1', 'name': '旧名字', 'screen_name': 'a', 'profile_image_url': 'p1'},
        {'id': '2', 'user_id': 'u1', 'name': '新名字', 'screen_name': 'a', 'profile_image_url': 'p2'},
        {'id': '3', 'user_id': 'u2', 'name': 'B', 'screen_name': 'b', 'profile_image_url': 'p3'},
        {'id': '4', 'user_id': '', 'name': '没有 ID'},
    ])
    profiles = db.list_user_profiles()
    assert [p['user_id'] for p in profiles] == ['u1', 'u2']
    assert profiles[0]['name'] == '旧名字'


def make_rows(count):
    return [{
        'id': str(1000 + i),
        'full_text': f'第 {i} 条\n第二行',
        'name': f'作者{i % 3}',
        'screen_name': f's{i % 3}',
        'url': f'https://x.com/s/status/{i}',
        'media': [{'type': 'photo', 'original': f'https://pbs.twimg.com/media/M{i:06d}?format=jpg&name=orig'}],
    } for i in range(count)]


@pytest.fixture
def viewer(qapp, db_pair, workdir, monkeypatch):
    """用临时数据库打开窗口，并提供等待后台扫描结束的方法"""
    import src.utils.DatabaseViewerDialog as module
    from downloader import update_config

    db, deleted_db = db_pair
    monkeypatch.setattr(module.globals_module, 'db', db)
    monkeypatch.setattr(module.globals_module, 'ddb', deleted_db)
    update_config({'download': {'base_path': str(workdir / 'downloads')}})

    opened = []

    def wait_idle(dialog, timeout=15):
        deadline = time.monotonic() + timeout
        while dialog._scan_thread is not None or dialog.worker is not None:
            assert time.monotonic() < deadline, '后台任务超时'
            loop = QEventLoop()
            QTimer.singleShot(10, loop.quit)
            loop.exec()

    def open_dialog():
        dialog = module.DatabaseViewerDialog()
        opened.append(dialog)
        wait_idle(dialog)
        return dialog

    open_dialog.wait_idle = wait_idle
    open_dialog.module = module
    yield open_dialog
    for dialog in opened:
        try:
            dialog.close()
        except RuntimeError:
            pass


def write_files(workdir, indexes):
    folder = workdir / 'downloads'
    folder.mkdir(exist_ok=True)
    for i in indexes:
        (folder / f'M{i:06d}.jpg').write_bytes(b'img')


def test_viewer_creates_no_per_row_widgets(viewer, db_pair, workdir):
    db, _deleted_db = db_pair
    db.insert_multiple(make_rows(2000))
    write_files(workdir, range(2000))

    dialog = viewer()

    assert dialog.model.rowCount() == 2000
    assert len(dialog.findChildren(viewer.module.QPushButton)) < 20
    assert dialog.model.index(0, 2).data() == '第 1999 条 第二行'
    assert dialog.model.index(0, 6).data(Qt.ToolTipRole) is None


def test_viewer_filters_rows(viewer, db_pair, workdir):
    db, _deleted_db = db_pair
    db.insert_multiple(make_rows(30))
    write_files(workdir, range(1, 30))

    dialog = viewer()
    dialog.filter_input.setText('作者1')
    dialog.apply_filter()
    assert dialog.model.rowCount() == 10

    dialog.filter_input.clear()
    dialog.only_missing_checkbox.setChecked(True)
    assert dialog.model.rowCount() == 1
    assert dialog.model.row_at(0).tweet_id == '1000'


def accept_everything(monkeypatch, module):
    monkeypatch.setattr(module.DeleteConfirmationDialog, 'exec', lambda self: QDialog.Accepted)
    monkeypatch.setattr(module.QMessageBox, 'information', lambda *args: None)
    monkeypatch.setattr(module.QMessageBox, 'question', lambda *args: QMessageBox.Yes)


def test_delete_invalid_records(viewer, db_pair, workdir, monkeypatch):
    db, _deleted_db = db_pair
    db.insert_multiple(make_rows(10))
    write_files(workdir, range(3, 10))
    accept_everything(monkeypatch, viewer.module)

    dialog = viewer()
    dialog.secondary_operation_confirmation('del')
    viewer.wait_idle(dialog)

    assert sorted(r['id'] for r in db.all()) == [str(1000 + i) for i in range(3, 10)]
    assert dialog.model.rowCount() == 7


@pytest.mark.parametrize('reverse_insert', [True, False])
def test_move_invalid_records_keeps_order(viewer, db_pair, workdir, monkeypatch, reverse_insert):
    from downloader import update_config

    db, deleted_db = db_pair
    db.insert_multiple(make_rows(10))
    write_files(workdir, range(3, 10))
    update_config({'general': {'reverse_insert': reverse_insert}})
    accept_everything(monkeypatch, viewer.module)

    dialog = viewer()
    dialog.secondary_operation_confirmation('mov')
    viewer.wait_idle(dialog)

    assert db.count() == 7
    moved = [r['id'] for r in deleted_db.all()]
    newest_first = ['1002', '1001', '1000']
    assert moved == (newest_first if reverse_insert else newest_first[::-1])


def test_move_large_batch_crosses_batches(viewer, db_pair, workdir, monkeypatch):
    db, deleted_db = db_pair
    db.insert_multiple(make_rows(450))
    write_files(workdir, [449])
    accept_everything(monkeypatch, viewer.module)

    dialog = viewer()
    dialog.secondary_operation_confirmation('mov')
    viewer.wait_idle(dialog)

    assert db.count() == 1
    assert deleted_db.count() == 449


def test_refuses_when_media_directory_is_empty(viewer, db_pair, monkeypatch):
    """路径填错或磁盘没挂上时，全部记录都会变成失效，不能让人一键删光"""
    db, _deleted_db = db_pair
    db.insert_multiple(make_rows(5))
    warnings = []
    monkeypatch.setattr(viewer.module.QMessageBox, 'warning', lambda *args: warnings.append(args))
    monkeypatch.setattr(viewer.module.DeleteConfirmationDialog, 'exec', lambda self: pytest.fail('不应该走到确认'))

    dialog = viewer()
    dialog.secondary_operation_confirmation('del')

    assert len(warnings) == 1
    assert db.count() == 5


def test_delete_selected_rows(viewer, db_pair, workdir, monkeypatch):
    db, _deleted_db = db_pair
    db.insert_multiple(make_rows(5))
    write_files(workdir, range(5))
    accept_everything(monkeypatch, viewer.module)

    dialog = viewer()
    dialog.table.selectRow(0)
    dialog.delete_selected()
    viewer.wait_idle(dialog)

    assert db.get_by_id('1004') is None
    assert db.count() == 4


def test_failed_delete_is_reported_and_window_recovers(viewer, db_pair, workdir, monkeypatch):
    db, _deleted_db = db_pair
    db.insert_multiple(make_rows(3))
    write_files(workdir, [1, 2])
    accept_everything(monkeypatch, viewer.module)
    warnings = []
    monkeypatch.setattr(viewer.module.QMessageBox, 'warning', lambda *args: warnings.append(args))

    dialog = viewer()

    def boom(**_kwargs):
        raise RuntimeError('磁盘已满')

    monkeypatch.setattr(db, 'remove', boom)
    dialog.secondary_operation_confirmation('del')
    viewer.wait_idle(dialog)

    assert '磁盘已满' in str(warnings[0])
    assert dialog.worker is None


def test_close_during_scan_does_not_crash(viewer, db_pair, workdir):
    db, _deleted_db = db_pair
    db.insert_multiple(make_rows(300))
    write_files(workdir, range(300))

    dialog = viewer()
    dialog.refresh_table()
    dialog.close()


def test_escape_during_scan_waits_for_the_thread(viewer, db_pair, workdir):
    """Esc 走 reject，不经过 closeEvent；线程比窗口活得久时整个程序会崩溃"""
    db, _deleted_db = db_pair
    db.insert_multiple(make_rows(300))
    write_files(workdir, range(300))

    dialog = viewer()
    dialog.refresh_table()
    thread = dialog._scan_thread
    dialog.reject()

    assert thread.isFinished()


def test_window_cannot_be_closed_during_a_move(viewer, db_pair, workdir, monkeypatch):
    db, _deleted_db = db_pair
    db.insert_multiple(make_rows(5))
    write_files(workdir, [4])
    accept_everything(monkeypatch, viewer.module)

    dialog = viewer()
    dialog.show()
    original_remove = db.remove
    released = threading.Event()

    def slow_remove(**kwargs):
        released.wait(10)
        return original_remove(**kwargs)

    monkeypatch.setattr(db, 'remove', slow_remove)
    dialog.secondary_operation_confirmation('del')

    dialog.reject()
    assert dialog.isVisible()
    assert dialog.close() is False
    QTest.keyClick(dialog.progress_dialog, Qt.Key_Escape)
    assert dialog.progress_dialog.isVisible()
    assert dialog.delete_selected_btn.isEnabled() is False
    first_worker = dialog.worker
    dialog.start_delete_records([1])
    assert dialog.worker is first_worker, '不能同时开始第二个操作'

    released.set()
    viewer.wait_idle(dialog)
    assert db.count() == 1
    assert dialog.progress_dialog.isVisible() is False


def test_context_menu_survives_a_model_reset(viewer, db_pair, workdir, monkeypatch):
    db, _deleted_db = db_pair
    db.insert_multiple(make_rows(5))
    write_files(workdir, range(5))
    dialog = viewer()
    dialog.show()
    copied = []

    class ClickingMenu(viewer.module.QMenu):
        def exec(self, *_args):
            dialog.model.clear()  # 菜单打开期间扫描结束
            self.actions()[1].trigger()

    monkeypatch.setattr(viewer.module, 'QMenu', ClickingMenu)
    monkeypatch.setattr(dialog, 'copy_cell', lambda row, column: copied.append((row.tweet_id, column)))
    position = dialog.table.visualRect(dialog.model.index(1, 0)).center()

    dialog.show_context_menu(position)

    assert copied == [('1003', 0)]


def test_locked_database_is_not_reported_as_skipped_rows(db_pair):
    """数据库被占用时不能当成这条数据有问题而跳过"""
    import sqlite3

    db, _deleted_db = db_pair
    blocker = sqlite3.connect('tweets.sqlite', isolation_level=None)
    blocker.execute('BEGIN IMMEDIATE')
    db._get_connection().execute('PRAGMA busy_timeout = 50')
    try:
        with pytest.raises(sqlite3.OperationalError):
            db.insert_multiple([{'id': '1', 'full_text': 'x'}])
    finally:
        blocker.execute('ROLLBACK')
        blocker.close()

    assert db.insert_multiple([{'id': '1', 'full_text': 'x'}]) == 1


def test_move_keeps_rows_when_deleted_db_is_locked(viewer, db_pair, workdir, monkeypatch):
    """删除库写不进去时，主库里的记录不能被删掉"""
    import sqlite3

    db, deleted_db = db_pair
    db.insert_multiple(make_rows(3))
    write_files(workdir, [2])
    accept_everything(monkeypatch, viewer.module)
    warnings = []
    monkeypatch.setattr(viewer.module.QMessageBox, 'warning', lambda *args: warnings.append(args))

    dialog = viewer()
    deleted_db._get_connection().execute('PRAGMA busy_timeout = 50')
    blocker = sqlite3.connect('deleted.sqlite', isolation_level=None)
    blocker.execute('BEGIN IMMEDIATE')
    try:
        dialog.secondary_operation_confirmation('mov')
        viewer.wait_idle(dialog)
    finally:
        blocker.execute('ROLLBACK')
        blocker.close()

    assert db.count() == 3
    assert deleted_db.count() == 0
    assert 'locked' in str(warnings[0])


def test_move_keeps_rows_the_deleted_db_rejected(viewer, db_pair, workdir, monkeypatch):
    db, deleted_db = db_pair
    db.insert_multiple(make_rows(3))
    write_files(workdir, [2])
    accept_everything(monkeypatch, viewer.module)
    monkeypatch.setattr(deleted_db, 'insert_multiple', lambda rows: 0)

    dialog = viewer()
    dialog.secondary_operation_confirmation('mov')
    viewer.wait_idle(dialog)

    assert db.count() == 3


def test_avatar_thread_starts_its_own_aria2(monkeypatch):
    """窗口没有常驻的 aria2，头像下载要自己启动"""
    import src.utils.ProfileImageCacheDialog as module

    manager = object()
    monkeypatch.setattr(module, 'init_global_aria2_manager', lambda: manager)
    thread = module.ProfileImageDownloadThread([], 'avatars')
    assert thread.aria2_manager is manager
    assert thread._is_cancelled is False


def test_settings_button_in_download_window_opens(qapp, workdir, monkeypatch):
    import downloader

    monkeypatch.setattr(downloader, 'init_global_aria2_manager', lambda: None)
    monkeypatch.setattr(downloader.Aria2SettingsDialog, 'exec', lambda self: 0)
    window = downloader.DownloadWindow([], base_path=str(workdir))
    window.open_settings()
    window.close()


def test_path_change_is_saved_once_when_editing_finishes(viewer, db_pair, workdir):
    from downloader import load_config

    dialog = viewer()
    new_path = str(workdir / 'other')
    dialog.path_input.setText(new_path)
    assert load_config().get('download', 'base_path') != new_path

    dialog.path_input.editingFinished.emit()
    viewer.wait_idle(dialog)
    assert load_config().get('download', 'base_path') == new_path
    assert not os.path.exists(new_path), '只读扫描不应该创建目录'
