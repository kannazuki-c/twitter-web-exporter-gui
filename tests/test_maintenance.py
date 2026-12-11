"""还原点、镜像同步保护、日志"""
import logging
import os
import sqlite3
import time

from database import TweetDatabase


def test_restore_point_uses_backup_api_and_retention(workdir, records):
    from downloader import update_config
    from src.utils.RestorePointManager import RestorePointManager

    db = TweetDatabase('tweets.sqlite')
    ddb = TweetDatabase('deleted.sqlite')
    db.insert_multiple(records)
    main_path, deleted_path = os.path.abspath('tweets.sqlite'), os.path.abspath('deleted.sqlite')

    update_config({'restore_point': {'auto_keep': 2}})
    manager = RestorePointManager()
    ok, manual_dir = manager.create_restore_point('手动', main_path, deleted_path)
    assert ok, manual_dir
    for i in range(4):
        ok, _ = manager.create_restore_point(f'自动{i}', main_path, deleted_path, auto=True)
        assert ok
        time.sleep(0.02)

    names = [p['name'] for p in manager.list_restore_points()]
    assert '手动' in names
    assert {n for n in names if n.startswith('自动')} == {'自动2', '自动3'}

    copy = sqlite3.connect(os.path.join(manual_dir, 'tweets.sqlite'))
    assert copy.execute('PRAGMA journal_mode').fetchone()[0] == 'delete'
    assert copy.execute('SELECT COUNT(*) FROM tweets').fetchone()[0] == db.count()
    copy.close()

    count = db.count()
    db.remove(tweet_id=records[1]['id'])
    # 读过删除库的连接要一并释放，否则 Windows 上无法替换文件
    db.get_paginated(per_page=5, exclude_db=ddb)
    db.close()
    ddb.close()

    ok, message = manager.restore_from_point(manual_dir, main_path, deleted_path, db, ddb)
    assert ok, message

    restored = TweetDatabase('tweets.sqlite')
    assert restored.count() == count and restored.get_by_id(records[1]['id']) is not None
    assert restored.iter_media()
    # 全文索引随数据库一起还原
    keyword = next(r['full_text'][:6] for r in records if len(r.get('full_text') or '') >= 6)
    assert restored.get_paginated(per_page=None, search_keyword=keyword)[1] >= 1
    restored.close()


def test_mirror_sync_refuses_when_source_shrinks(workdir):
    from src.utils.BackupManager import BackupManager

    manager = BackupManager()
    os.makedirs('src_dir')
    os.makedirs('dst_dir')
    for i in range(10):
        open(os.path.join('dst_dir', f'{i}.jpg'), 'w').write('x')
    open(os.path.join('src_dir', '0.jpg'), 'w').write('x')

    ok, reason = manager._sync_directory(os.path.abspath('src_dir'), os.path.abspath('dst_dir'), 'mirror')
    assert not ok and '中止' in reason
    assert len(os.listdir('dst_dir')) == 10, '备份文件被删除了'

    for i in range(1, 9):
        open(os.path.join('src_dir', f'{i}.jpg'), 'w').write('x')
    ok, reason = manager._sync_directory(os.path.abspath('src_dir'), os.path.abspath('dst_dir'), 'mirror')
    assert ok, reason
    assert sorted(os.listdir('dst_dir')) == sorted(os.listdir('src_dir'))


def test_successful_sync_records_time_and_stays_in_sync(workdir):
    from src.utils.BackupManager import BackupDestination, BackupManager, read_last_sync_at

    TweetDatabase('tweets.sqlite').close()
    TweetDatabase('deleted.sqlite').close()
    manager = BackupManager()
    destination = BackupDestination(path=os.path.abspath('backup_dst'))
    os.makedirs('backup_dst')

    ok, message = manager.sync_destination(destination)

    assert ok, message
    assert read_last_sync_at() > 0
    # 记录时间不能改动被同步的配置文件，否则同步一结束就又显示“需要同步”
    status = manager.check_destination_status(destination)
    assert not status.config_need_sync and not status.needs_sync


def test_setup_logging_writes_file(workdir):
    from log_setup import setup_logging

    root = logging.getLogger()
    saved = root.handlers[:]
    level = root.level
    root.handlers[:] = []
    try:
        log_path = setup_logging()
        logging.getLogger('test').info('hello log')
        for handler in root.handlers:
            handler.flush()
        with open(log_path, encoding='utf-8') as f:
            assert 'hello log' in f.read()
    finally:
        for handler in root.handlers:
            handler.close()
        root.handlers[:] = saved
        root.setLevel(level)
