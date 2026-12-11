"""数据库层：迁移、media 表、触发器、ATTACH 排除、全文搜索、连接池、标签"""
import json
import sqlite3
import threading

import pytest

from database import SCHEMA_VERSION, TweetDatabase
from tweet_utils import MEDIA_EXTRACTOR_VERSION, extract_author_fields, iter_tweet_media


def _tweet(tweet_id, text='hello', **fields):
    return {'id': tweet_id, 'full_text': text, 'name': 'Alice', 'screen_name': 'alice', 'user_id': '1',
            'media': [], **fields}


def test_media_table_matches_extractor(db_pair, records):
    db, _ = db_pair
    assert db.insert_multiple(records) == len(records)
    assert db.insert_multiple(records[:3]) == 0, '重复插入应全部跳过'
    expected = sum(len(list(iter_tweet_media(r))) for r in records)
    assert len(db.iter_media()) == expected
    assert sqlite3.connect('tweets.sqlite').execute('PRAGMA journal_mode').fetchone()[0] == 'wal'


def test_author_columns_use_fallback(db_pair, records):
    db, _ = db_pair
    db.insert_multiple(records)
    author = extract_author_fields(records[0])
    tweets, total = db.get_paginated(per_page=50, author_key='screen_name', author_value=author['screen_name'])
    assert total >= 1
    assert all(extract_author_fields(t)['screen_name'] == author['screen_name'] for t in tweets)


def test_exclusion_via_attach(db_pair, records):
    db, deleted_db = db_pair
    db.insert_multiple(records)
    victim = records[0]['id']
    deleted_db.insert(db.get_by_id(victim))

    tweets, total = db.get_paginated(per_page=None, exclude_db=deleted_db)
    assert total == len(records) - 1 and victim not in {t['id'] for t in tweets}
    assert victim not in {row['record_id'] for row in db.iter_media(exclude_db=deleted_db)}
    assert db.get_tweet_position(records[1]['id'], exclude_db=deleted_db) >= 1


def test_delete_trigger_cleans_media_and_bumps_version(db_pair, records):
    db, _ = db_pair
    db.insert_multiple(records)
    version = db.version
    victim = next(r for r in records if list(iter_tweet_media(r)))['id']
    before = db.iter_media()
    victim_media = sum(1 for row in before if row['record_id'] == victim)

    db.remove(tweet_id=victim)

    assert db.version == version + 1
    assert len(db.iter_media()) == len(before) - victim_media


def test_update_rebuilds_media(db_pair, records):
    db, _ = db_pair
    db.insert_multiple(records)
    tweet = db.get_by_id(next(r for r in records if list(iter_tweet_media(r)))['id'])
    tweet['media'] = []
    tweet.setdefault('metadata', {}).pop('quoted_status_result', None)
    assert db.update(tweet['id'], tweet)
    assert not [row for row in db.iter_media() if row['record_id'] == tweet['id']]


def test_row_only_fields_stay_out_of_raw_data(db_pair):
    db, _ = db_pair
    db.insert(_tweet('1'))
    tweet = db.get_by_id('1')
    assert tweet['bookmarked_at'] > 0 and tweet['doc_id'] == 1
    db.update('1', tweet)
    raw = sqlite3.connect('tweets.sqlite').execute("SELECT raw_data FROM tweets WHERE id = '1'").fetchone()[0]
    assert 'bookmarked_at' not in json.loads(raw) and 'doc_id' not in json.loads(raw)


def test_bookmarked_at_survives_move_between_databases(db_pair):
    db, deleted_db = db_pair
    db.insert(_tweet('1', bookmarked_at=1234567890))
    deleted_db.insert({k: v for k, v in db.get_by_id('1').items() if k != 'doc_id'})
    assert deleted_db.get_by_id('1')['bookmarked_at'] == 1234567890


def test_old_program_writes_are_reindexed_on_open(workdir, records):
    """模拟旧版本程序：用原始 SQL 写入，下次打开时自动补齐"""
    db = TweetDatabase('main.sqlite')
    db.insert_multiple(records)
    db.close()

    legacy = dict(next(r for r in records if list(iter_tweet_media(r))))
    legacy['id'] = 'legacy-1'
    conn = sqlite3.connect('main.sqlite')
    conn.execute('INSERT INTO tweets (id, name, screen_name, media, raw_data) VALUES (?, NULL, NULL, ?, ?)',
                 (legacy['id'], json.dumps(legacy.get('media', [])), json.dumps(legacy)))
    conn.commit()
    conn.close()

    db = TweetDatabase('main.sqlite')
    rows = [row for row in db.iter_media() if row['record_id'] == 'legacy-1']
    assert len(rows) == len(list(iter_tweet_media(legacy)))
    screen_name = sqlite3.connect('main.sqlite').execute(
        "SELECT screen_name FROM tweets WHERE id = 'legacy-1'").fetchone()[0]
    assert screen_name == extract_author_fields(legacy)['screen_name']
    db.close()


def test_rows_written_by_v1_program_get_v2_columns(workdir, records):
    """第二阶段的程序会把 media_indexed 置 1，但不写 v2 新增列，下次打开时也要补齐"""
    db = TweetDatabase('main.sqlite')
    db.insert_multiple(records)
    db.close()

    conn = sqlite3.connect('main.sqlite')
    conn.execute('UPDATE media SET source_url = NULL, author_screen_name = \'\'')
    conn.commit()
    conn.close()

    db = TweetDatabase('main.sqlite')
    rows, _ = db.query_media(per_page=1000)
    assert rows and all(row['source_url'] is not None for row in rows)
    db.close()


def _create_v0_database(path, records):
    conn = sqlite3.connect(path)
    conn.execute('''CREATE TABLE tweets (doc_id INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
        created_at TEXT, full_text TEXT, name TEXT, screen_name TEXT, views_count INTEGER, url TEXT,
        media TEXT, raw_data TEXT)''')
    conn.execute('CREATE INDEX idx_tweets_id ON tweets(id)')
    for r in records:
        conn.execute('INSERT INTO tweets (id, name, screen_name, full_text, media, raw_data) VALUES (?,?,?,?,?,?)',
                     (r['id'], r.get('name'), r.get('screen_name'), r.get('full_text'),
                      json.dumps(r.get('media', [])), json.dumps(r)))
    conn.commit()
    conn.close()


def test_migrate_from_version_0(workdir, records):
    _create_v0_database('old.sqlite', records)

    db = TweetDatabase('old.sqlite')

    conn = sqlite3.connect('old.sqlite')
    assert conn.execute('PRAGMA user_version').fetchone()[0] == SCHEMA_VERSION
    columns = {row[1] for row in conn.execute('PRAGMA table_info(tweets)')}
    assert {'user_id', 'media_indexed', 'bookmarked_at', 'profile_image_url'} <= columns
    assert conn.execute('SELECT COUNT(*) FROM tweets WHERE media_indexed = 0').fetchone()[0] == 0
    # 迁移前入库的推文入库时间未知
    assert conn.execute('SELECT COUNT(*) FROM tweets WHERE bookmarked_at IS NOT NULL').fetchone()[0] == 0
    assert len(db.iter_media()) == sum(len(list(iter_tweet_media(r))) for r in records)
    # 迁移过程中建的全文索引可用
    keyword = next(r['full_text'][:6] for r in records if len(r.get('full_text') or '') >= 6)
    assert db.get_paginated(per_page=None, search_keyword=keyword)[1] >= 1
    conn.close()
    db.close()


def test_migrate_keeps_old_program_compatible(workdir, records):
    """迁移后旧版程序的写法（不认识新列）仍然能写入"""
    _create_v0_database('old.sqlite', records[:2])
    TweetDatabase('old.sqlite').close()

    conn = sqlite3.connect('old.sqlite')
    conn.execute("INSERT INTO tweets (id, full_text, name, screen_name, media, raw_data) "
                 "VALUES ('x', '旧版写入的正文', 'n', 's', '[]', '{\"id\": \"x\"}')")
    conn.execute("DELETE FROM tweets WHERE id = ?", (records[0]['id'],))
    conn.commit()
    conn.close()

    db = TweetDatabase('old.sqlite')
    assert db.get_paginated(per_page=None, search_keyword='旧版写入', search_in_text=True)[1] == 1
    db.close()


def test_failed_migration_leaves_database_untouched_and_can_retry(workdir, records, monkeypatch):
    import database

    _create_v0_database('old.sqlite', records)
    # 不能用 monkeypatch.undo()：它会把 workdir 夹具切换的工作目录一起撤销
    with monkeypatch.context() as patch:
        patch.setattr(database, '_FTS_REBUILD', 'INSERT INTO no_such_table VALUES (1)')
        with pytest.raises(sqlite3.OperationalError):
            TweetDatabase('old.sqlite')

    conn = sqlite3.connect('old.sqlite')
    assert conn.execute('PRAGMA user_version').fetchone()[0] == 1, 'v1 已完成，v2 应整体回滚'
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}
    assert 'tweets_fts' not in tables and 'trg_tweets_fts_update' not in tables and 'tags' not in tables
    conn.close()

    db = TweetDatabase('old.sqlite')
    keyword = next(r['full_text'][:6] for r in records if len(r.get('full_text') or '') >= 6)
    assert db.get_paginated(per_page=None, search_keyword=keyword)[1] >= 1
    assert len(db.iter_media()) == sum(len(list(iter_tweet_media(r))) for r in records)
    db.close()


def test_without_fts_search_falls_back_to_like(workdir, monkeypatch):
    import database

    broken = list(database._FTS_SCHEMA)
    broken[0] = "CREATE VIRTUAL TABLE tweets_fts USING no_such_module(name)"
    monkeypatch.setattr(database, '_FTS_SCHEMA', broken)

    db = TweetDatabase('main.sqlite')
    db.insert(_tweet('1', '一段足够长的正文'))
    db.update('1', _tweet('1', '修改后的正文'))

    assert db.get_paginated(per_page=None, search_keyword='修改后', search_in_text=True)[1] == 1
    db.remove(tweet_id='1')
    db.close()


@pytest.mark.parametrize('raw', ['[1, 2]', '"text"', '{"id": "x", "created_at": 12345}',
                                 '{"id": "x", "media": "oops"}', 'not json'])
def test_malformed_rows_do_not_block_startup(workdir, raw):
    conn = sqlite3.connect('bad.sqlite')
    conn.execute('''CREATE TABLE tweets (doc_id INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
        created_at TEXT, full_text TEXT, name TEXT, screen_name TEXT, views_count INTEGER, url TEXT,
        media TEXT, raw_data TEXT)''')
    conn.execute("INSERT INTO tweets (id, raw_data) VALUES ('x', ?)", (raw,))
    conn.execute("INSERT INTO tweets (id, raw_data) VALUES ('y', ?)", (json.dumps(_tweet('y')),))
    conn.commit()
    conn.close()

    db = TweetDatabase('bad.sqlite')

    assert db.count() == 2
    assert db.exists('y')
    pending = sqlite3.connect('bad.sqlite').execute('SELECT COUNT(*) FROM tweets WHERE media_indexed = 0').fetchone()[0]
    assert pending == 0
    db.close()


def test_bad_date_does_not_break_insert(db_pair):
    db, _ = db_pair
    assert db.insert({**_tweet('1'), 'created_at': 12345, 'media': [
        {'type': 'photo', 'original': 'https://pbs.twimg.com/media/ABC?format=jpg&name=orig'}]}) > 0
    assert len(db.iter_media()) == 1


def test_failed_insert_does_not_leak_into_next_commit(db_pair):
    db, _ = db_pair
    with pytest.raises(Exception):
        db.insert({**_tweet('bad'), 'full_text': object()})
    db.insert(_tweet('good'))
    assert db.exists('good') and not db.exists('bad')


def test_insert_multiple_skips_only_the_bad_record(db_pair):
    db, _ = db_pair
    assert db.insert_multiple([_tweet('1'), {**_tweet('2'), 'full_text': object()}, _tweet('3')]) == 2
    assert db.exists('1') and db.exists('3') and not db.exists('2')


def test_media_extractor_version_change_rebuilds(workdir, records):
    db = TweetDatabase('main.sqlite')
    db.insert_multiple(records)
    expected = len(db.iter_media())
    db.close()

    conn = sqlite3.connect('main.sqlite')
    conn.execute("UPDATE meta SET value = '0' WHERE key = 'media_extractor_version'")
    conn.commit()
    conn.close()

    db = TweetDatabase('main.sqlite')
    assert len(db.iter_media()) == expected
    version = sqlite3.connect('main.sqlite').execute(
        "SELECT value FROM meta WHERE key = 'media_extractor_version'").fetchone()[0]
    assert version == str(MEDIA_EXTRACTOR_VERSION)
    db.close()


# ---- 全文搜索 ----

@pytest.fixture
def search_db(db_pair):
    db, _ = db_pair
    db.insert_multiple([
        _tweet('1', '今天的天气真不错 Sunny Day'),
        _tweet('2', '小姐姐的照片'),
        _tweet('3', '100% 纯净_测试', name='Bob', screen_name='bob_99'),
        _tweet('4', 'quote "inside" text'),
    ])
    return db


def _search(db, keyword, **kwargs):
    options = {'search_in_name': False, 'search_in_screen_name': False, 'search_in_text': True, **kwargs}
    return {t['id'] for t in db.get_paginated(per_page=None, search_keyword=keyword, **options)[0]}


def test_fts_substring_match(search_db):
    assert _search(search_db, '天气真') == {'1'}


def test_fts_is_case_insensitive(search_db):
    assert _search(search_db, 'sunny') == {'1'}
    assert _search(search_db, 'SUNNY DAY') == {'1'}


def test_short_keyword_falls_back_to_like(search_db):
    assert _search(search_db, '小姐') == {'2'}
    assert _search(search_db, '天') == {'1'}


def test_keyword_wildcards_are_literal(search_db):
    assert _search(search_db, '%') == {'3'}
    assert _search(search_db, '_') == {'3'}
    assert _search(search_db, '0%') == {'3'}
    assert _search(search_db, '纯净_测') == {'3'}


def test_fts_handles_query_syntax_in_keyword(search_db):
    assert _search(search_db, '"inside"') == {'4'}
    assert _search(search_db, 'AND OR NOT') == set()
    assert _search(search_db, 'a* (b') == set()


def test_search_column_selection(search_db):
    assert _search(search_db, 'bob_99', search_in_text=False, search_in_screen_name=True) == {'3'}
    assert _search(search_db, 'bob_99') == set()
    # 一列都没选时不做关键词过滤（与旧版本一致）
    assert len(_search(search_db, 'bob_99', search_in_text=False)) == 4


def test_fts_follows_update_and_delete(search_db):
    tweet = search_db.get_by_id('2')
    tweet['full_text'] = '换了一段新的正文'
    search_db.update('2', tweet)
    assert _search(search_db, '小姐姐') == set()
    assert _search(search_db, '新的正文') == {'2'}

    search_db.remove(tweet_id='2')
    assert _search(search_db, '新的正文') == set()


# ---- 画廊查询 ----

def test_query_media_pagination_and_type(db_pair, records):
    db, _ = db_pair
    db.insert_multiple(records)
    everything, total = db.query_media(per_page=1000)
    assert total == len(everything) == len(db.iter_media())
    # 顺序：最新推文在前，同一推文内按媒体顺序
    assert [(r['doc_id'], r['position']) for r in everything] == sorted(
        [(r['doc_id'], r['position']) for r in everything], key=lambda x: (-x[0], x[1]))

    page2, _ = db.query_media(page=2, per_page=3)
    assert page2 == everything[3:6]

    photos, photo_total = db.query_media(per_page=1000, media_type='photo')
    assert photo_total == sum(1 for r in everything if r['type'] == 'photo')
    assert all(r['type'] == 'photo' for r in photos)


def test_query_media_keep_filters_before_paging(db_pair, records):
    db, _ = db_pair
    db.insert_multiple(records)
    everything, _ = db.query_media(per_page=1000)
    rows, total = db.query_media(page=1, per_page=2, keep=lambda row: row['type'] == 'video')
    assert total == sum(1 for r in everything if r['type'] == 'video')
    assert len(rows) == min(2, total)


def test_query_media_author_matches_quoted_author(db_pair, records):
    db, _ = db_pair
    db.insert_multiple(records)
    quoted = next(r for r in db.query_media(per_page=1000)[0] if r['is_quoted'])
    rows, _ = db.query_media(per_page=1000, author_key='screen_name', author_value=quoted['author_screen_name'])
    assert quoted['media_id'] in {r['media_id'] for r in rows}


# ---- 连接池 ----

def test_concurrent_reads_during_writes(db_pair):
    db, _ = db_pair
    db.insert_multiple([_tweet(str(i), f'第{i}条') for i in range(50)])
    errors = []

    def reader():
        try:
            for _ in range(30):
                assert db.count() >= 50
                db.get_paginated(per_page=5, search_keyword='第1')
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    def writer():
        try:
            for i in range(50, 90):
                db.insert(_tweet(str(i)))
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=reader) for _ in range(12)] + [threading.Thread(target=writer)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    assert db.count() == 90


def test_reader_cannot_write(db_pair):
    db, _ = db_pair
    with db._read() as reader:
        with pytest.raises(sqlite3.OperationalError):
            reader.conn.execute("INSERT INTO meta (key, value) VALUES ('a', 'b')")


def test_close_releases_files_and_reopens_lazily(db_pair):
    db, deleted_db = db_pair
    db.insert(_tweet('1'))
    deleted_db.insert(_tweet('2'))
    db.get_paginated(per_page=5, exclude_db=deleted_db)

    db.close()
    deleted_db.close()
    assert db._reader_count == 0 and db._idle_readers == []

    # 句柄都释放后才能在 Windows 上替换数据库文件
    import os
    os.replace('deleted.sqlite', 'moved.sqlite')
    os.replace('moved.sqlite', 'deleted.sqlite')

    assert db.count() == 1


# ---- 作者与统计 ----

def test_list_authors_groups_by_user_and_uses_latest_name(db_pair):
    db, deleted_db = db_pair
    db.insert(_tweet('1', user_id='7', screen_name='old_name', name='旧名字'))
    db.insert(_tweet('2', user_id='7', screen_name='new_name', name='新名字', profile_image_url='https://x/a.jpg'))
    db.insert(_tweet('3', user_id='8', screen_name='other', name='Other'))

    authors, total = db.list_authors(exclude_db=deleted_db)

    assert total == 2
    assert authors[0]['screen_name'] == 'new_name' and authors[0]['name'] == '新名字'
    assert authors[0]['tweet_count'] == 2
    assert authors[0]['profile_image_url'] == 'https://x/a.jpg'


def test_list_authors_keyword_and_exclusion(db_pair):
    db, deleted_db = db_pair
    db.insert(_tweet('1', user_id='7', screen_name='alpha', name='A'))
    db.insert(_tweet('2', user_id='8', screen_name='beta', name='B'))
    deleted_db.insert(_tweet('2', user_id='8', screen_name='beta', name='B'))

    assert db.list_authors(keyword='ALPH')[1] == 1
    assert db.list_authors(exclude_db=deleted_db)[1] == 1


def test_author_cache_follows_writes_in_both_databases(db_pair):
    db, deleted_db = db_pair
    db.insert(_tweet('1', user_id='7', screen_name='alpha'))
    assert db.list_authors(exclude_db=deleted_db)[1] == 1

    db.insert(_tweet('2', user_id='8', screen_name='beta'))
    assert db.list_authors(exclude_db=deleted_db)[1] == 2

    deleted_db.insert(_tweet('2', user_id='8', screen_name='beta'))
    assert db.list_authors(exclude_db=deleted_db)[1] == 1
    assert db.list_authors()[1] == 2


def test_iter_media_order_and_exclusion(db_pair, records):
    db, deleted_db = db_pair
    db.insert_multiple(records)
    ordered = [(row['record_id'], row['media_id']) for row in db.iter_media()]
    expected = [(r['id'], ref.media_id) for r in reversed(records) for ref in iter_tweet_media(r)]
    assert ordered == expected


def test_stats(db_pair, records):
    db, deleted_db = db_pair
    db.insert_multiple(records)
    stats = db.get_stats(exclude_db=deleted_db)
    rows = db.iter_media()
    assert stats['tweets'] == len(records)
    assert stats['photos'] + stats['videos'] == len(rows)
    assert stats['unique_media'] == len({r['media_id'] for r in rows})
    assert stats['last_bookmarked_at'] > 0


# ---- 标签 ----

def test_tag_lifecycle(db_pair):
    db, _ = db_pair
    db.insert(_tweet('1'))
    tag = db.create_tag('收藏')
    assert db.create_tag('收藏')['id'] == tag['id'], '同名标签应复用'

    version = db.version
    assert db.set_tweet_tag('1', tag['id'], True)
    assert db.version > version
    assert db.get_tags_for_tweets(['1']) == {'1': [{'id': tag['id'], 'name': '收藏'}]}
    assert db.list_tags()[0]['tweet_count'] == 1
    assert db.get_paginated(per_page=None, tag_id=tag['id'])[1] == 1

    assert db.rename_tag(tag['id'], '精选')
    assert db.get_tags_for_tweets(['1'])['1'][0]['name'] == '精选'

    assert db.set_tweet_tag('1', tag['id'], False)
    assert db.get_paginated(per_page=None, tag_id=tag['id'])[1] == 0


def test_tag_names_are_case_insensitive(db_pair):
    db, _ = db_pair
    first = db.create_tag('Cat')
    assert db.create_tag('cat')['id'] == first['id']
    other = db.create_tag('Dog')
    assert db.rename_tag(other['id'], 'CAT') is False


def test_tag_unknown_id_is_rejected(db_pair):
    db, _ = db_pair
    db.insert(_tweet('1'))
    assert db.set_tweet_tag('1', 999, True) is False
    assert db.delete_tag(999) is False


def test_deleting_tweet_or_tag_removes_links(db_pair):
    db, _ = db_pair
    db.insert_multiple([_tweet('1'), _tweet('2')])
    tag = db.create_tag('t')
    db.set_tweet_tag('1', tag['id'], True)
    db.set_tweet_tag('2', tag['id'], True)

    db.remove(tweet_id='1')
    assert db.list_tags()[0]['tweet_count'] == 1

    db.delete_tag(tag['id'])
    assert db.get_tags_for_tweets(['2']) == {}


def test_tag_filter_applies_to_gallery(db_pair, records):
    db, _ = db_pair
    db.insert_multiple(records)
    target = next(r for r in records if list(iter_tweet_media(r)))
    tag = db.create_tag('t')
    db.set_tweet_tag(target['id'], tag['id'], True)

    rows, total = db.query_media(per_page=100, tag_id=tag['id'])

    assert total == len(list(iter_tweet_media(target)))
    assert {r['record_id'] for r in rows} == {target['id']}
