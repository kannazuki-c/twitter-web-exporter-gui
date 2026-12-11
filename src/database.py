# -*- coding: utf-8 -*-
"""
SQLite 数据库管理模块
用于替代 TinyDB，提升数据处理性能
"""

import sqlite3
import json
import logging
import os
import time
from contextlib import contextmanager
from typing import Callable, List, Dict, Any, Optional
from threading import Condition, Lock, RLock

from tweet_utils import (
    MEDIA_EXTRACTOR_VERSION, build_media_source_info, extract_author_fields, iter_tweet_media
)

logger = logging.getLogger(__name__)

# 数据库结构版本（PRAGMA user_version），新增迁移时 +1 并在 _MIGRATIONS 里追加
SCHEMA_VERSION = 2

_AUTHOR_COLUMNS = ('screen_name', 'name', 'user_id')

# 只存在于数据库列、不写进 raw_data 的字段（读取时附加到记录上）
_ROW_ONLY_KEYS = ('doc_id', 'bookmarked_at')
_RECORD_COLUMNS = 'doc_id, raw_data, bookmarked_at'

# 打开数据库时等待写锁的时长。大库的结构迁移要几十秒
_INIT_BUSY_TIMEOUT_MS = 10 * 60 * 1000
_BUSY_TIMEOUT_MS = 30 * 1000

# 批量删除时每条 SQL 的 doc_id 个数
_REMOVE_BATCH_SIZE = 5000

# 只读连接数上限。Web 服务每个请求一个线程，线程本地连接会被反复创建，所以用固定大小的连接池
_MAX_READERS = 8

# trigram 分词最短能匹配 3 个字符，更短的关键词回退到 LIKE
_FTS_MIN_KEYWORD_LENGTH = 3

# media 表与触发器：删除推文时自动清理媒体行；raw_data 被任何代码（包括旧版本程序）修改时，
# 把该行标记为待重建，下次打开数据库时自动补齐
_MEDIA_SCHEMA = [
    '''
    CREATE TABLE IF NOT EXISTS media (
        doc_id INTEGER NOT NULL,
        position INTEGER NOT NULL,
        record_id TEXT NOT NULL,
        media_id TEXT NOT NULL,
        type TEXT NOT NULL,
        url TEXT NOT NULL,
        source_tweet_id TEXT,
        is_quoted INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (doc_id, position)
    )
    ''',
    'CREATE INDEX IF NOT EXISTS idx_media_media_id ON media(media_id)',
    '''
    CREATE TRIGGER IF NOT EXISTS trg_tweets_delete_media AFTER DELETE ON tweets
    BEGIN
        DELETE FROM media WHERE doc_id = OLD.doc_id;
    END
    ''',
    '''
    CREATE TRIGGER IF NOT EXISTS trg_tweets_update_media AFTER UPDATE OF raw_data ON tweets
    BEGIN
        UPDATE tweets SET media_indexed = 0 WHERE doc_id = NEW.doc_id;
    END
    ''',
]


def _migrate_v1(cursor: sqlite3.Cursor):
    """v1：user_id 列、作者字段索引、media 表、meta 表"""
    columns = {row[1] for row in cursor.execute('PRAGMA table_info(tweets)')}
    if 'user_id' not in columns:
        cursor.execute('ALTER TABLE tweets ADD COLUMN user_id TEXT')
    if 'media_indexed' not in columns:
        # 0 = 作者列与 media 表尚未根据 raw_data 生成，打开数据库时会自动补齐（相当于历史数据回填）
        cursor.execute('ALTER TABLE tweets ADD COLUMN media_indexed INTEGER NOT NULL DEFAULT 0')
    # id 列的 UNIQUE 约束已自带索引
    cursor.execute('DROP INDEX IF EXISTS idx_tweets_id')
    for column in _AUTHOR_COLUMNS:
        cursor.execute(f'CREATE INDEX IF NOT EXISTS idx_tweets_{column} ON tweets({column})')
    cursor.execute('CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)')
    for statement in _MEDIA_SCHEMA:
        cursor.execute(statement)


# 全文索引：外部内容表，正文只存一份，由触发器同步（旧版本程序写入时同样会触发）
_FTS_SCHEMA = [
    '''
    CREATE VIRTUAL TABLE IF NOT EXISTS tweets_fts USING fts5(
        name, screen_name, full_text,
        content='tweets', content_rowid='doc_id', tokenize='trigram'
    )
    ''',
    '''
    CREATE TRIGGER IF NOT EXISTS trg_tweets_fts_insert AFTER INSERT ON tweets
    BEGIN
        INSERT INTO tweets_fts(rowid, name, screen_name, full_text)
        VALUES (NEW.doc_id, NEW.name, NEW.screen_name, NEW.full_text);
    END
    ''',
    '''
    CREATE TRIGGER IF NOT EXISTS trg_tweets_fts_delete AFTER DELETE ON tweets
    BEGIN
        INSERT INTO tweets_fts(tweets_fts, rowid, name, screen_name, full_text)
        VALUES ('delete', OLD.doc_id, OLD.name, OLD.screen_name, OLD.full_text);
    END
    ''',
    '''
    CREATE TRIGGER IF NOT EXISTS trg_tweets_fts_update AFTER UPDATE OF name, screen_name, full_text ON tweets
    BEGIN
        INSERT INTO tweets_fts(tweets_fts, rowid, name, screen_name, full_text)
        VALUES ('delete', OLD.doc_id, OLD.name, OLD.screen_name, OLD.full_text);
        INSERT INTO tweets_fts(rowid, name, screen_name, full_text)
        VALUES (NEW.doc_id, NEW.name, NEW.screen_name, NEW.full_text);
    END
    ''',
]

_FTS_REBUILD = "INSERT INTO tweets_fts(tweets_fts) VALUES ('rebuild')"

# media 表 v2 新增列：画廊直接查询，不再解析 raw_data。source_url 为 NULL 表示该行由旧版本写入
_MEDIA_V2_COLUMNS = {
    'thumb_id': "TEXT NOT NULL DEFAULT ''",
    'width': 'INTEGER NOT NULL DEFAULT 0',
    'height': 'INTEGER NOT NULL DEFAULT 0',
    'author_screen_name': "TEXT NOT NULL DEFAULT ''",
    'author_name': "TEXT NOT NULL DEFAULT ''",
    'author_user_id': "TEXT NOT NULL DEFAULT ''",
    'source_url': 'TEXT',
    'source_created_ts': 'INTEGER NOT NULL DEFAULT 0',
}


def _migrate_v2(cursor: sqlite3.Cursor):
    """v2：入库时间、头像地址、media 表的画廊字段、全文索引、标签"""
    columns = {row[1] for row in cursor.execute('PRAGMA table_info(tweets)')}
    if 'bookmarked_at' not in columns:
        # 毫秒时间戳；迁移前入库的推文入库时间未知，保持 NULL
        cursor.execute('ALTER TABLE tweets ADD COLUMN bookmarked_at INTEGER')
    if 'profile_image_url' not in columns:
        cursor.execute("ALTER TABLE tweets ADD COLUMN profile_image_url TEXT")

    media_columns = {row[1] for row in cursor.execute('PRAGMA table_info(media)')}
    for column, definition in _MEDIA_V2_COLUMNS.items():
        if column not in media_columns:
            cursor.execute(f'ALTER TABLE media ADD COLUMN {column} {definition}')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_media_order ON media(doc_id DESC, position ASC)')
    for column in ('author_screen_name', 'author_name', 'author_user_id'):
        cursor.execute(f'CREATE INDEX IF NOT EXISTS idx_media_{column} ON media({column})')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS tags (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE COLLATE NOCASE,
            created_at INTEGER NOT NULL
        )
    ''')
    # 用推文 ID 而不是 doc_id 关联：doc_id 在主库和删除库之间移动时会变化
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS tweet_tags (
            tweet_id TEXT NOT NULL,
            tag_id INTEGER NOT NULL,
            PRIMARY KEY (tweet_id, tag_id)
        )
    ''')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_tweet_tags_tag ON tweet_tags(tag_id)')
    cursor.execute('''
        CREATE TRIGGER IF NOT EXISTS trg_tweets_delete_tags AFTER DELETE ON tweets
        BEGIN
            DELETE FROM tweet_tags WHERE tweet_id = OLD.id;
        END
    ''')

    try:
        cursor.execute(_FTS_SCHEMA[0])
    except sqlite3.OperationalError as exc:
        # 没有 FTS5 / trigram 的 SQLite 上回退到 LIKE 搜索。此时不能建触发器
        logger.warning('全文索引不可用，搜索将回退到 LIKE: %s', exc)
        return

    # 这之后的失败不能吞掉：触发器和空索引并存时，任何更新都会报 malformed。
    # 异常抛出后整个迁移回滚，数据库保持原样，下次启动重试
    for statement in _FTS_SCHEMA[1:]:
        cursor.execute(statement)
    cursor.execute(_FTS_REBUILD)


_MIGRATIONS = {
    1: _migrate_v1,
    2: _migrate_v2,
}


def _like_pattern(keyword: str) -> str:
    """子串匹配的 LIKE 模式，关键词里的通配符按字面值处理（配合 ESCAPE '\\' 使用）"""
    escaped = keyword.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
    return f'%{escaped}%'


class _Reader:
    """连接池里的一个只读连接"""
    __slots__ = ('conn', 'attached_path', 'generation')

    def __init__(self, conn: sqlite3.Connection, generation: int):
        self.conn = conn
        self.attached_path = None
        self.generation = generation


class TweetDatabase:
    """推文数据库管理类"""

    def __init__(self, db_path: str):
        """
        初始化数据库连接

        Args:
            db_path: 数据库文件路径
        """
        self.db_path = db_path
        self._lock = RLock()  # 写连接的锁；读操作走连接池，不受写操作阻塞
        self._conn = None
        self._reader_cond = Condition()
        self._idle_readers = []
        self._reader_count = 0
        self._reader_generation = 0
        self._fts_enabled = False
        self._authors_cache = None
        # 数据版本号：每次写入 +1，供上层缓存判断是否需要失效
        self._version = 0
        self._watch_conn = None
        self._watch_lock = Lock()
        self._last_data_version = None
        self._init_db()

    @property
    def version(self) -> int:
        self._sync_external_changes()
        return self._version

    def _read_data_version(self) -> int:
        """调用方需持有 self._watch_lock"""
        if self._watch_conn is None:
            self._watch_conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=30)
        return self._watch_conn.execute('PRAGMA data_version').fetchone()[0]

    def _sync_external_changes(self):
        """后台服务和桌面窗口都会写同一个库，另一个进程写入后这里的缓存也要失效。

        data_version 在同一条连接上比较才有意义，所以用一条只做这件事的连接。
        """
        with self._watch_lock:
            data_version = self._read_data_version()
            changed = self._last_data_version is not None and data_version != self._last_data_version
            self._last_data_version = data_version
        if changed:
            with self._lock:
                self._version += 1

    def _bump_version(self):
        with self._lock:
            self._version += 1
        # 自己的写入已经计过数，不要再被当成外部变化。这里即使同时吞掉一次外部写入也没关系：缓存已经失效了
        with self._watch_lock:
            if self._last_data_version is not None:
                self._last_data_version = self._read_data_version()

    def _open_reader(self, generation: int) -> _Reader:
        conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA query_only = ON')
        return _Reader(conn, generation)

    def _acquire_reader(self) -> _Reader:
        with self._reader_cond:
            while True:
                if self._idle_readers:
                    return self._idle_readers.pop()
                if self._reader_count < _MAX_READERS:
                    self._reader_count += 1
                    generation = self._reader_generation
                    break
                self._reader_cond.wait(timeout=30)
        try:
            return self._open_reader(generation)
        except Exception:
            with self._reader_cond:
                self._reader_count -= 1
                self._reader_cond.notify_all()
            raise

    def _release_reader(self, reader: _Reader):
        with self._reader_cond:
            if reader.generation == self._reader_generation:
                self._idle_readers.append(reader)
            else:
                # close() 之后才归还的连接：数据库文件可能即将被替换，不能留着
                reader.conn.close()
                self._reader_count -= 1
            self._reader_cond.notify_all()

    @contextmanager
    def _read(self):
        """借出一个只读连接。WAL 模式下读不会被写阻塞，读之间也不再互相排队"""
        reader = self._acquire_reader()
        try:
            yield reader
        finally:
            self._release_reader(reader)

    def _get_connection(self) -> sqlite3.Connection:
        """获取写连接（调用方需持有 self._lock）"""
        if self._conn is None:
            self._conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=30)
            self._conn.row_factory = sqlite3.Row
            # WAL：读写互不阻塞，也更不容易因中途崩溃损坏
            self._conn.execute('PRAGMA journal_mode=WAL')
            self._conn.execute('PRAGMA synchronous=NORMAL')
        return self._conn

    def _init_db(self):
        """初始化数据库表结构并执行迁移"""
        with self._lock:
            conn = self._get_connection()
            cursor = conn.cursor()
            # 另一个进程可能正在做耗时的迁移，这里要等它做完，而不是 30 秒后报 database is locked
            cursor.execute(f'PRAGMA busy_timeout = {_INIT_BUSY_TIMEOUT_MS}')

            cursor.execute('''
                CREATE TABLE IF NOT EXISTS tweets (
                    doc_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    id TEXT UNIQUE NOT NULL,
                    created_at TEXT,
                    full_text TEXT,
                    name TEXT,
                    screen_name TEXT,
                    views_count INTEGER,
                    url TEXT,
                    media TEXT,
                    raw_data TEXT
                )
            ''')

            conn.commit()
            current = cursor.execute('PRAGMA user_version').fetchone()[0]
            for target in range(current + 1, SCHEMA_VERSION + 1):
                logger.info('数据库 %s 迁移到结构版本 %d', self.db_path, target)
                # 每个版本在一个事务里完成（user_version 也在事务内），失败时不留下半成品
                cursor.execute('BEGIN IMMEDIATE')
                try:
                    # 拿到写锁后再确认一次：等待期间另一个进程可能已经完成了这一步
                    if cursor.execute('PRAGMA user_version').fetchone()[0] >= target:
                        conn.rollback()
                        continue
                    _MIGRATIONS[target](cursor)
                    cursor.execute(f'PRAGMA user_version = {target}')
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise

            # 媒体提取规则变化时整表重建
            row = cursor.execute("SELECT value FROM meta WHERE key = 'media_extractor_version'").fetchone()
            if row is None or row[0] != str(MEDIA_EXTRACTOR_VERSION):
                cursor.execute('DELETE FROM media')
                cursor.execute('UPDATE tweets SET media_indexed = 0')
                cursor.execute(
                    "INSERT OR REPLACE INTO meta (key, value) VALUES ('media_extractor_version', ?)",
                    (str(MEDIA_EXTRACTOR_VERSION),)
                )
                conn.commit()

            # 中间版本写入的行缺少 v2 字段（source_url 为 NULL），标记后在下面统一补齐
            cursor.execute('''
                UPDATE tweets SET media_indexed = 0
                WHERE media_indexed = 1 AND doc_id IN (SELECT doc_id FROM media WHERE source_url IS NULL)
            ''')

            self._reindex_pending(cursor)
            conn.commit()
            cursor.execute(f'PRAGMA busy_timeout = {_BUSY_TIMEOUT_MS}')

            self._fts_enabled = cursor.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'tweets_fts'"
            ).fetchone() is not None

    def _reindex_pending(self, cursor: sqlite3.Cursor, batch_size: int = 500):
        """为 media_indexed = 0 的行重新生成作者列和 media 表（迁移回填、旧版本程序写入的数据）"""
        total = cursor.execute('SELECT COUNT(*) FROM tweets WHERE media_indexed = 0').fetchone()[0]
        if not total:
            return
        logger.info('数据库 %s 正在为 %d 条推文生成媒体索引', self.db_path, total)
        last_doc_id = 0
        while True:
            rows = cursor.execute(
                'SELECT doc_id, raw_data FROM tweets WHERE media_indexed = 0 AND doc_id > ? ORDER BY doc_id LIMIT ?',
                (last_doc_id, batch_size)
            ).fetchall()
            if not rows:
                break
            for row in rows:
                last_doc_id = row['doc_id']
                try:
                    record = json.loads(row['raw_data']) if row['raw_data'] else {}
                except (TypeError, ValueError):
                    record = {}
                try:
                    author = extract_author_fields(record)
                    cursor.execute(
                        'UPDATE tweets SET name = ?, screen_name = ?, user_id = ?, profile_image_url = ? WHERE doc_id = ?',
                        (author['name'], author['screen_name'], author['user_id'], author['profile_image_url'],
                         row['doc_id'])
                    )
                    self._index_media(cursor, row['doc_id'], record)
                except Exception:
                    # 这里在启动时运行，一条异常数据不能让程序打不开
                    logger.exception('无法解析推文 doc_id=%s，已跳过它的媒体索引', row['doc_id'])
                    cursor.execute('DELETE FROM media WHERE doc_id = ?', (row['doc_id'],))
                    cursor.execute('UPDATE tweets SET media_indexed = 1 WHERE doc_id = ?', (row['doc_id'],))

    def _index_media(self, cursor: sqlite3.Cursor, doc_id: int, record: Dict[str, Any]):
        """根据推文内容重建该行的 media 记录"""
        cursor.execute('DELETE FROM media WHERE doc_id = ?', (doc_id,))
        record_id = str(record.get('id', '') or '')
        sources = {}
        rows = []
        for ref in iter_tweet_media(record):
            if ref.is_quoted not in sources:
                sources[ref.is_quoted] = build_media_source_info(record, ref.is_quoted)
            source = sources[ref.is_quoted]
            rows.append((
                doc_id, ref.position, record_id, ref.media_id, ref.type, ref.url,
                source['tweet_id'], int(ref.is_quoted), ref.thumb_id, ref.width, ref.height,
                source['screen_name'], source['name'], source['user_id'],
                source['tweet_url'], source['created_at_ts']
            ))
        cursor.executemany(
            'INSERT OR REPLACE INTO media (doc_id, position, record_id, media_id, type, url, source_tweet_id, is_quoted, '
            'thumb_id, width, height, author_screen_name, author_name, author_user_id, source_url, source_created_ts) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            rows
        )
        cursor.execute('UPDATE tweets SET media_indexed = 1 WHERE doc_id = ?', (doc_id,))

    @staticmethod
    def _dump_record(data: Dict[str, Any]) -> str:
        return json.dumps({k: v for k, v in data.items() if k not in _ROW_ONLY_KEYS}, ensure_ascii=False)

    def _insert_row(self, cursor: sqlite3.Cursor, data: Dict[str, Any]) -> int:
        author = extract_author_fields(data)
        cursor.execute('''
            INSERT INTO tweets (id, created_at, full_text, name, screen_name, user_id, profile_image_url,
                                views_count, url, media, raw_data, bookmarked_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            data.get('id'),
            data.get('created_at'),
            data.get('full_text'),
            author['name'],
            author['screen_name'],
            author['user_id'],
            author['profile_image_url'],
            data.get('views_count'),
            data.get('url'),
            json.dumps(data.get('media', []), ensure_ascii=False),
            self._dump_record(data),
            # 在主库和删除库之间移动时保留原来的入库时间
            data.get('bookmarked_at') or int(time.time() * 1000)
        ))
        doc_id = cursor.lastrowid
        self._index_media(cursor, doc_id, data)
        return doc_id

    def _exclusion_clause(self, reader: _Reader, exclude_db: Optional['TweetDatabase'], column: str = 'id') -> Optional[str]:
        """把另一个库（删除库）ATTACH 到这个读连接上，返回排除其中推文的 SQL 条件"""
        if exclude_db is None or exclude_db is self:
            return None
        path = os.path.abspath(exclude_db.db_path)
        if reader.attached_path != path:
            if reader.attached_path:
                reader.conn.execute('DETACH DATABASE excl')
                reader.attached_path = None
            reader.conn.execute('ATTACH DATABASE ? AS excl', (path,))
            reader.attached_path = path
        return f'{column} NOT IN (SELECT id FROM excl.tweets)'

    def _search_condition(self, keyword: str, in_name: bool, in_screen_name: bool, in_text: bool,
                          params: list) -> Optional[str]:
        """关键词搜索条件：3 个字符以上走全文索引，否则走 LIKE"""
        columns = [
            column for column, enabled in (('name', in_name), ('screen_name', in_screen_name), ('full_text', in_text))
            if enabled
        ]
        if not columns:
            return None
        if self._fts_enabled and len(keyword) >= _FTS_MIN_KEYWORD_LENGTH:
            phrase = '"' + keyword.replace('"', '""') + '"'
            params.append('{' + ' '.join(columns) + '} : ' + phrase)
            return 'doc_id IN (SELECT rowid FROM tweets_fts WHERE tweets_fts MATCH ?)'
        params.extend([_like_pattern(keyword)] * len(columns))
        return '(' + ' OR '.join(f"{column} LIKE ? ESCAPE '\\'" for column in columns) + ')'

    def _build_filters(
        self,
        reader: _Reader,
        exclude_ids: set = None,
        exclude_db: Optional['TweetDatabase'] = None,
        search_keyword: str = None,
        search_in_name: bool = True,
        search_in_screen_name: bool = True,
        search_in_text: bool = True,
        author_key: str = None,
        author_value: str = None,
        tag_id: int = None
    ) -> tuple:
        conditions = []
        params = []

        exclusion = self._exclusion_clause(reader, exclude_db)
        if exclusion:
            conditions.append(exclusion)

        if exclude_ids:
            placeholders = ','.join('?' * len(exclude_ids))
            conditions.append(f'id NOT IN ({placeholders})')
            params.extend(list(exclude_ids))

        if search_keyword:
            condition = self._search_condition(
                search_keyword, search_in_name, search_in_screen_name, search_in_text, params
            )
            if condition:
                conditions.append(condition)

        if author_key in _AUTHOR_COLUMNS and author_value is not None:
            conditions.append(f'{author_key} = ?')
            params.append(str(author_value))

        if tag_id is not None:
            conditions.append('id IN (SELECT tweet_id FROM tweet_tags WHERE tag_id = ?)')
            params.append(int(tag_id))

        where_clause = ('WHERE ' + ' AND '.join(conditions)) if conditions else ''
        return where_clause, params

    def _row_to_dict(self, row: sqlite3.Row) -> Dict[str, Any]:
        """将数据库行转换为字典格式（兼容 TinyDB 格式）"""
        if row is None:
            return None

        # 从 raw_data 恢复完整数据
        raw_data = json.loads(row['raw_data']) if row['raw_data'] else {}

        # 添加 doc_id（兼容 TinyDB）
        raw_data['doc_id'] = row['doc_id']
        raw_data['bookmarked_at'] = row['bookmarked_at']

        return raw_data

    def all(self) -> List[Dict[str, Any]]:
        """
        获取所有记录

        Returns:
            所有推文记录的列表
        """
        with self._read() as reader:
            cursor = reader.conn.cursor()
            cursor.execute(f'SELECT {_RECORD_COLUMNS} FROM tweets ORDER BY doc_id ASC')
            rows = cursor.fetchall()
            return [self._row_to_dict(row) for row in rows]

    def list_record_summaries(self) -> List[tuple]:
        """列出全部推文的展示字段，最新在前；不读取 raw_data。

        Returns:
            [(doc_id, id, created_at, full_text, name, views_count, url), ...]
        """
        with self._read() as reader:
            rows = reader.conn.execute('''
                SELECT doc_id, id, created_at, full_text, name, views_count, url
                FROM tweets ORDER BY doc_id DESC
            ''')
            return [tuple(row) for row in rows.fetchall()]

    def list_user_profiles(self) -> List[Dict[str, str]]:
        """按入库顺序列出每个作者最早的一条资料（按 user_id 去重），不读取 raw_data"""
        with self._read() as reader:
            rows = reader.conn.execute('''
                SELECT user_id, name, screen_name, profile_image_url
                FROM tweets WHERE user_id IS NOT NULL AND user_id != '' ORDER BY doc_id ASC
            ''').fetchall()
        users = {}
        for row in rows:
            if row['user_id'] not in users:
                users[row['user_id']] = {
                    'user_id': row['user_id'],
                    'name': row['name'] or '',
                    'screen_name': row['screen_name'] or '',
                    'profile_image_url': row['profile_image_url'] or '',
                }
        return list(users.values())

    def get_all_ids(self) -> set:
        """
        获取所有记录的 id 集合（高性能方法）

        Returns:
            所有推文 id 的集合
        """
        with self._read() as reader:
            cursor = reader.conn.cursor()
            cursor.execute('SELECT id FROM tweets')
            return {row[0] for row in cursor.fetchall()}

    def insert(self, data: Dict[str, Any]) -> int:
        """
        插入单条记录

        Args:
            data: 推文数据字典

        Returns:
            插入记录的 doc_id，id 重复时返回 -1
        """
        with self._lock:
            conn = self._get_connection()
            cursor = conn.cursor()
            try:
                doc_id = self._insert_row(cursor, data)
                conn.commit()
            except sqlite3.IntegrityError:
                conn.rollback()
                return -1
            except Exception:
                # 不回滚的话，写了一半的行会被下一次提交带进数据库
                conn.rollback()
                raise
            self._bump_version()
            return doc_id

    def insert_multiple(self, data_list: List[Dict[str, Any]]) -> int:
        """
        批量插入记录

        Args:
            data_list: 推文数据字典列表

        Returns:
            成功插入的记录数
        """
        if not data_list:
            return 0

        with self._lock:
            conn = self._get_connection()
            cursor = conn.cursor()
            inserted_count = 0
            # 先显式开启事务：否则最外层 SAVEPOINT 的 RELEASE 会逐条提交
            if not conn.in_transaction:
                cursor.execute('BEGIN')

            for data in data_list:
                cursor.execute('SAVEPOINT insert_one')
                try:
                    self._insert_row(cursor, data)
                    cursor.execute('RELEASE SAVEPOINT insert_one')
                    inserted_count += 1
                except sqlite3.OperationalError:
                    # 数据库被另一个进程占用、磁盘写满：不是这一条数据的问题，整批失败，让调用方知道
                    conn.rollback()
                    raise
                except Exception as exc:
                    # id 重复或数据异常，只回滚这一条
                    cursor.execute('ROLLBACK TO SAVEPOINT insert_one')
                    cursor.execute('RELEASE SAVEPOINT insert_one')
                    if not isinstance(exc, sqlite3.IntegrityError):
                        logger.exception('跳过无法入库的推文: %s', data.get('id') if isinstance(data, dict) else data)

            conn.commit()
            if inserted_count:
                self._bump_version()
            return inserted_count

    def remove(self, doc_ids: List[int] = None, tweet_id: str = None) -> int:
        """
        删除记录（media 表由触发器同步清理）

        Args:
            doc_ids: 要删除的 doc_id 列表
            tweet_id: 要删除的推文 id

        Returns:
            删除的记录数
        """
        with self._lock:
            conn = self._get_connection()
            cursor = conn.cursor()

            removed = 0
            if doc_ids:
                doc_ids = list(doc_ids)
                # 一次一批：IN 列表的长度受 SQLite 变量个数上限约束
                for start in range(0, len(doc_ids), _REMOVE_BATCH_SIZE):
                    batch = doc_ids[start:start + _REMOVE_BATCH_SIZE]
                    placeholders = ','.join('?' * len(batch))
                    cursor.execute(f'DELETE FROM tweets WHERE doc_id IN ({placeholders})', batch)
                    removed += cursor.rowcount
            elif tweet_id:
                cursor.execute('DELETE FROM tweets WHERE id = ?', (tweet_id,))
                removed = cursor.rowcount
            else:
                return 0

            conn.commit()
            if removed:
                self._bump_version()
            return removed

    def get_by_id(self, tweet_id: str) -> Optional[Dict[str, Any]]:
        """
        通过推文 id 获取记录

        Args:
            tweet_id: 推文 id

        Returns:
            推文数据字典，如果不存在返回 None
        """
        with self._read() as reader:
            cursor = reader.conn.cursor()
            cursor.execute(f'SELECT {_RECORD_COLUMNS} FROM tweets WHERE id = ?', (tweet_id,))
            row = cursor.fetchone()
            return self._row_to_dict(row)

    def get_by_doc_id(self, doc_id: int) -> Optional[Dict[str, Any]]:
        """
        通过 doc_id 获取记录

        Args:
            doc_id: 文档 id

        Returns:
            推文数据字典，如果不存在返回 None
        """
        with self._read() as reader:
            cursor = reader.conn.cursor()
            cursor.execute(f'SELECT {_RECORD_COLUMNS} FROM tweets WHERE doc_id = ?', (doc_id,))
            row = cursor.fetchone()
            return self._row_to_dict(row)

    def count(self) -> int:
        """
        获取记录总数

        Returns:
            记录总数
        """
        with self._read() as reader:
            cursor = reader.conn.cursor()
            cursor.execute('SELECT COUNT(*) FROM tweets')
            return cursor.fetchone()[0]

    def get_tweet_position(self, tweet_id: str, exclude_ids: set = None,
                           exclude_db: Optional['TweetDatabase'] = None) -> int:
        """
        获取推文在所有推文中的位置（按doc_id倒序排列）

        Args:
            tweet_id: 推文 id
            exclude_ids: 要排除的推文id集合
            exclude_db: 要排除其中推文的另一个库（通常是删除库）

        Returns:
            推文位置（从1开始），如果不存在返回 -1
        """
        with self._read() as reader:
            cursor = reader.conn.cursor()

            cursor.execute('SELECT doc_id FROM tweets WHERE id = ?', (tweet_id,))
            row = cursor.fetchone()
            if not row:
                return -1

            where_clause, params = self._build_filters(reader, exclude_ids=exclude_ids, exclude_db=exclude_db)
            # 排名 = 所有 doc_id 大于目标的记录数 + 1（倒序排列）
            joiner = 'AND' if where_clause else 'WHERE'
            cursor.execute(
                f'SELECT COUNT(*) FROM tweets {where_clause} {joiner} doc_id > ?',
                params + [row[0]]
            )
            return cursor.fetchone()[0] + 1

    def get_paginated(self, page: int = 1, per_page: Optional[int] = 10, exclude_ids: set = None,
                      search_keyword: str = None, search_in_name: bool = True,
                      search_in_screen_name: bool = True, search_in_text: bool = True,
                      exclude_db: Optional['TweetDatabase'] = None,
                      author_key: str = None, author_value: str = None, tag_id: int = None) -> tuple:
        """
        分页获取记录（按doc_id倒序，即最新的在前）

        Args:
            page: 页码（从1开始）
            per_page: 每页数量；None 表示返回全部
            exclude_ids: 要排除的推文id集合
            search_keyword: 搜索关键词
            search_in_name: 是否搜索作者昵称
            search_in_screen_name: 是否搜索作者ID
            search_in_text: 是否搜索正文
            exclude_db: 要排除其中推文的另一个库（通常是删除库），用子查询实现，不受参数个数限制
            author_key: 作者精确筛选字段（screen_name / name / user_id）
            author_value: 作者精确筛选值
            tag_id: 只返回带有该标签的推文

        Returns:
            (记录列表, 总数)
        """
        with self._read() as reader:
            cursor = reader.conn.cursor()

            where_clause, params = self._build_filters(
                reader,
                exclude_ids=exclude_ids,
                exclude_db=exclude_db,
                search_keyword=search_keyword,
                search_in_name=search_in_name,
                search_in_screen_name=search_in_screen_name,
                search_in_text=search_in_text,
                author_key=author_key,
                author_value=author_value,
                tag_id=tag_id
            )

            if per_page is None:
                cursor.execute(f'SELECT {_RECORD_COLUMNS} FROM tweets {where_clause} ORDER BY doc_id DESC', params)
                records = [self._row_to_dict(row) for row in cursor.fetchall()]
                return records, len(records)

            cursor.execute(f'SELECT COUNT(*) FROM tweets {where_clause}', params)
            total = cursor.fetchone()[0]

            offset = (page - 1) * per_page
            cursor.execute(
                f'SELECT {_RECORD_COLUMNS} FROM tweets {where_clause} ORDER BY doc_id DESC LIMIT ? OFFSET ?',
                params + [per_page, offset]
            )
            return [self._row_to_dict(row) for row in cursor.fetchall()], total

    def iter_media(self, exclude_db: Optional['TweetDatabase'] = None) -> List[Dict[str, Any]]:
        """
        列出全部媒体（含引用推文的媒体），最新推文在前；不需要解析 raw_data。

        Returns:
            [{'record_id', 'media_id', 'type', 'url', 'is_quoted'}, ...]
        """
        with self._read() as reader:
            cursor = reader.conn.cursor()
            exclusion = self._exclusion_clause(reader, exclude_db, column='record_id')
            where_clause = f'WHERE {exclusion}' if exclusion else ''
            # 按 idx_media_order 的顺序读取，不需要排序，也不需要关联 tweets 表
            cursor.execute(f'''
                SELECT record_id, media_id, type, url, is_quoted
                FROM media {where_clause}
                ORDER BY doc_id DESC, position ASC
            ''')
            return [dict(row) for row in cursor.fetchall()]

    def get_record_ids(self, exclude_db: Optional['TweetDatabase'] = None, search_keyword: str = None,
                       search_in_name: bool = True, search_in_screen_name: bool = True,
                       search_in_text: bool = True, author_key: str = None, author_value: str = None,
                       tag_id: int = None) -> List[tuple]:
        """按时间线顺序返回符合条件的 (doc_id, 推文 ID)，不读取 raw_data"""
        with self._read() as reader:
            where_clause, params = self._build_filters(
                reader,
                exclude_db=exclude_db,
                search_keyword=search_keyword,
                search_in_name=search_in_name,
                search_in_screen_name=search_in_screen_name,
                search_in_text=search_in_text,
                author_key=author_key,
                author_value=author_value,
                tag_id=tag_id
            )
            rows = reader.conn.execute(f'SELECT doc_id, id FROM tweets {where_clause} ORDER BY doc_id DESC', params)
            return [(row[0], row[1]) for row in rows.fetchall()]

    def get_by_doc_ids(self, doc_ids: List[int]) -> List[Dict[str, Any]]:
        """按给定顺序返回多条记录"""
        if not doc_ids:
            return []
        placeholders = ','.join('?' * len(doc_ids))
        with self._read() as reader:
            rows = reader.conn.execute(
                f'SELECT {_RECORD_COLUMNS} FROM tweets WHERE doc_id IN ({placeholders})', list(doc_ids)
            ).fetchall()
        by_id = {row['doc_id']: self._row_to_dict(row) for row in rows}
        return [by_id[doc_id] for doc_id in doc_ids if doc_id in by_id]

    def get_full_texts(self, doc_ids: List[int]) -> Dict[int, str]:
        """批量读取正文列，不读 raw_data"""
        doc_ids = list(set(doc_ids))
        if not doc_ids:
            return {}
        placeholders = ','.join('?' * len(doc_ids))
        with self._read() as reader:
            rows = reader.conn.execute(
                f'SELECT doc_id, full_text FROM tweets WHERE doc_id IN ({placeholders})', doc_ids
            ).fetchall()
        return {row['doc_id']: row['full_text'] or '' for row in rows}

    def get_media_by_doc_ids(self, doc_ids: List[int]) -> List[Dict[str, Any]]:
        """这些推文的全部媒体（含引用推文的媒体），按给定推文顺序、推文内顺序排列"""
        order = {doc_id: i for i, doc_id in enumerate(doc_ids)}
        rows = []
        ids = list(order)
        with self._read() as reader:
            # 分批查询，避开 SQLite 的参数个数上限
            for start in range(0, len(ids), 500):
                batch = ids[start:start + 500]
                placeholders = ','.join('?' * len(batch))
                rows.extend(map(dict, reader.conn.execute(
                    f'SELECT * FROM media WHERE doc_id IN ({placeholders})', batch
                ).fetchall()))
        rows.sort(key=lambda row: (order[row['doc_id']], row['position']))
        return rows

    def query_media(self, page: int = 1, per_page: int = 50, media_type: str = 'all',
                    exclude_db: Optional['TweetDatabase'] = None, search_keyword: str = None,
                    search_in_name: bool = True, search_in_screen_name: bool = True, search_in_text: bool = True,
                    author_key: str = None, author_value: str = None, tag_id: int = None,
                    keep: Optional[Callable[[Dict[str, Any]], bool]] = None) -> tuple:
        """
        画廊分页查询，全部在 media 表上完成，不解析 raw_data。

        作者筛选匹配媒体的来源作者（引用推文的媒体算被引用的作者）；
        关键词和标签筛选匹配媒体所在的那条推文。

        Args:
            keep: 无法用 SQL 表达的额外筛选（如“是否已下载”），此时在应用层分页

        Returns:
            (媒体行列表, 总数)
        """
        with self._read() as reader:
            tweet_where, params = self._build_filters(
                reader,
                exclude_db=exclude_db,
                search_keyword=search_keyword,
                search_in_name=search_in_name,
                search_in_screen_name=search_in_screen_name,
                search_in_text=search_in_text,
                tag_id=tag_id
            )
            conditions = []
            if tweet_where:
                conditions.append(f'm.doc_id IN (SELECT doc_id FROM tweets {tweet_where})')
            if media_type != 'all':
                conditions.append('m.type = ?')
                params.append(media_type)
            if author_key in _AUTHOR_COLUMNS and author_value is not None:
                conditions.append(f'm.author_{author_key} = ?')
                params.append(str(author_value))
            where_clause = ('WHERE ' + ' AND '.join(conditions)) if conditions else ''
            order = 'ORDER BY m.doc_id DESC, m.position ASC'
            offset = (page - 1) * per_page

            if keep is not None:
                rows = reader.conn.execute(f'SELECT m.* FROM media m {where_clause} {order}', params).fetchall()
                matched = [row for row in map(dict, rows) if keep(row)]
                return matched[offset:offset + per_page], len(matched)

            total = reader.conn.execute(f'SELECT COUNT(*) FROM media m {where_clause}', params).fetchone()[0]
            rows = reader.conn.execute(
                f'SELECT m.* FROM media m {where_clause} {order} LIMIT ? OFFSET ?',
                params + [per_page, offset]
            ).fetchall()
            return [dict(row) for row in rows], total

    def _all_authors(self, exclude_db: Optional['TweetDatabase']) -> List[Dict[str, Any]]:
        """全部作者的统计。聚合要扫描整张表，所以按数据版本缓存，数据不变时翻页和搜索都不再查询"""
        key = (self.version, exclude_db.version if exclude_db else 0, id(exclude_db))
        cached = self._authors_cache
        if cached and cached[0] == key:
            return cached[1]

        with self._read() as reader:
            conditions = ["COALESCE(NULLIF(t.user_id, ''), t.screen_name, '') <> ''"]
            exclusion = self._exclusion_clause(reader, exclude_db, column='t.id')
            if exclusion:
                conditions.append(exclusion)
            # SQLite 保证只有一个 MAX() 的聚合查询里，裸列取自最大值所在的行，所以名字和头像是最新的
            rows = reader.conn.execute(f'''
                SELECT COALESCE(NULLIF(t.user_id, ''), t.screen_name) AS author_key,
                       MAX(t.doc_id) AS last_doc_id,
                       t.user_id AS user_id, t.screen_name AS screen_name, t.name AS name,
                       t.profile_image_url AS profile_image_url,
                       COUNT(*) AS tweet_count,
                       SUM((SELECT COUNT(*) FROM media m WHERE m.doc_id = t.doc_id AND m.is_quoted = 0)) AS media_count
                FROM tweets t WHERE {' AND '.join(conditions)}
                GROUP BY author_key
            ''').fetchall()
        authors = [dict(row) for row in rows]
        self._authors_cache = (key, authors)
        return authors

    def list_authors(self, page: int = 1, per_page: int = 60, keyword: str = None, sort: str = 'tweets',
                     exclude_db: Optional['TweetDatabase'] = None) -> tuple:
        """
        作者列表：每个作者的推文数、媒体数和最近入库的推文。

        以 user_id 区分作者（改名后仍是同一人），老数据没有 user_id 时退回 screen_name；
        展示用的名字和头像取该作者最新一条推文的值。

        Returns:
            (作者列表, 总数)
        """
        authors = self._all_authors(exclude_db)
        if keyword:
            needle = keyword.casefold()
            authors = [
                author for author in authors
                if needle in (author['screen_name'] or '').casefold() or needle in (author['name'] or '').casefold()
            ]
        sort_keys = {
            'tweets': lambda a: (-a['tweet_count'], -a['last_doc_id']),
            'media': lambda a: (-(a['media_count'] or 0), -a['last_doc_id']),
            'recent': lambda a: -a['last_doc_id'],
            'name': lambda a: (a['screen_name'] or '').casefold(),
        }
        ordered = sorted(authors, key=sort_keys.get(sort, sort_keys['tweets']))
        start = (page - 1) * per_page
        return [dict(author) for author in ordered[start:start + per_page]], len(ordered)

    def get_stats(self, exclude_db: Optional['TweetDatabase'] = None) -> Dict[str, Any]:
        """仪表盘统计：只读索引列，不解析 raw_data"""
        with self._read() as reader:
            exclusion = self._exclusion_clause(reader, exclude_db)
            where_clause = f'WHERE {exclusion}' if exclusion else ''
            media_exclusion = self._exclusion_clause(reader, exclude_db, column='record_id')
            media_where = f'WHERE {media_exclusion}' if media_exclusion else ''
            conn = reader.conn
            tweets, last_bookmarked_at = conn.execute(
                f'SELECT COUNT(*), MAX(bookmarked_at) FROM tweets {where_clause}'
            ).fetchone()
            authors = conn.execute(
                f"SELECT COUNT(DISTINCT COALESCE(NULLIF(user_id, ''), screen_name)) FROM tweets {where_clause}"
            ).fetchone()[0]
            media_counts = {
                row[0]: row[1]
                for row in conn.execute(f'SELECT type, COUNT(*) FROM media {media_where} GROUP BY type').fetchall()
            }
            unique_media = conn.execute(f'SELECT COUNT(DISTINCT media_id) FROM media {media_where}').fetchone()[0]
            tags = conn.execute('SELECT COUNT(*) FROM tags').fetchone()[0]
        return {
            'tweets': tweets,
            'authors': authors,
            'photos': media_counts.get('photo', 0),
            'videos': media_counts.get('video', 0),
            'unique_media': unique_media,
            'tags': tags,
            'last_bookmarked_at': last_bookmarked_at,
        }

    def list_tags(self) -> List[Dict[str, Any]]:
        """全部标签及其推文数，按名称排序"""
        with self._read() as reader:
            rows = reader.conn.execute('''
                SELECT t.id, t.name, COUNT(tt.tweet_id) AS tweet_count
                FROM tags t LEFT JOIN tweet_tags tt ON tt.tag_id = t.id
                GROUP BY t.id ORDER BY t.name COLLATE NOCASE
            ''').fetchall()
            return [dict(row) for row in rows]

    def get_tags_for_tweets(self, tweet_ids: List[str]) -> Dict[str, List[Dict[str, Any]]]:
        """批量查询推文的标签：{推文 ID: [{'id', 'name'}, ...]}"""
        result = {}
        ids = [str(tweet_id) for tweet_id in tweet_ids if tweet_id]
        if not ids:
            return result
        with self._read() as reader:
            for start in range(0, len(ids), 500):
                chunk = ids[start:start + 500]
                placeholders = ','.join('?' * len(chunk))
                rows = reader.conn.execute(f'''
                    SELECT tt.tweet_id, t.id, t.name FROM tweet_tags tt JOIN tags t ON t.id = tt.tag_id
                    WHERE tt.tweet_id IN ({placeholders}) ORDER BY t.name COLLATE NOCASE
                ''', chunk).fetchall()
                for row in rows:
                    result.setdefault(row['tweet_id'], []).append({'id': row['id'], 'name': row['name']})
        return result

    def create_tag(self, name: str) -> Dict[str, Any]:
        """创建标签；同名（不区分大小写）时返回已有标签"""
        with self._lock:
            conn = self._get_connection()
            conn.execute(
                'INSERT OR IGNORE INTO tags (name, created_at) VALUES (?, ?)', (name, int(time.time() * 1000))
            )
            row = conn.execute('SELECT id, name FROM tags WHERE name = ?', (name,)).fetchone()
            conn.commit()
            self._bump_version()
            return dict(row)

    def rename_tag(self, tag_id: int, name: str) -> bool:
        """重命名标签；新名字已被其他标签占用时返回 False"""
        with self._lock:
            conn = self._get_connection()
            try:
                updated = conn.execute('UPDATE tags SET name = ? WHERE id = ?', (name, tag_id)).rowcount
                conn.commit()
            except sqlite3.IntegrityError:
                conn.rollback()
                return False
            if updated:
                self._bump_version()
            return bool(updated)

    def delete_tag(self, tag_id: int) -> bool:
        with self._lock:
            conn = self._get_connection()
            conn.execute('DELETE FROM tweet_tags WHERE tag_id = ?', (tag_id,))
            deleted = conn.execute('DELETE FROM tags WHERE id = ?', (tag_id,)).rowcount
            conn.commit()
            if deleted:
                self._bump_version()
            return bool(deleted)

    def set_tweet_tag(self, tweet_id: str, tag_id: int, attached: bool) -> bool:
        """给推文加上或去掉一个标签；标签不存在时返回 False"""
        with self._lock:
            conn = self._get_connection()
            if conn.execute('SELECT 1 FROM tags WHERE id = ?', (tag_id,)).fetchone() is None:
                return False
            if attached:
                conn.execute('INSERT OR IGNORE INTO tweet_tags (tweet_id, tag_id) VALUES (?, ?)', (tweet_id, tag_id))
            else:
                conn.execute('DELETE FROM tweet_tags WHERE tweet_id = ? AND tag_id = ?', (tweet_id, tag_id))
            conn.commit()
            self._bump_version()
            return True

    def exists(self, tweet_id: str) -> bool:
        """
        检查推文 id 是否存在

        Args:
            tweet_id: 推文 id

        Returns:
            是否存在
        """
        with self._read() as reader:
            cursor = reader.conn.cursor()
            cursor.execute('SELECT 1 FROM tweets WHERE id = ? LIMIT 1', (tweet_id,))
            return cursor.fetchone() is not None

    def update(self, tweet_id: str, data: Dict[str, Any]) -> bool:
        """
        更新推文记录

        Args:
            tweet_id: 推文 id
            data: 完整的推文数据字典

        Returns:
            是否更新成功
        """
        with self._lock:
            conn = self._get_connection()
            cursor = conn.cursor()
            author = extract_author_fields(data)

            try:
                cursor.execute('''
                    UPDATE tweets SET
                        created_at = ?,
                        full_text = ?,
                        name = ?,
                        screen_name = ?,
                        user_id = ?,
                        profile_image_url = ?,
                        views_count = ?,
                        url = ?,
                        media = ?,
                        raw_data = ?
                    WHERE id = ?
                ''', (
                    data.get('created_at'),
                    data.get('full_text'),
                    author['name'],
                    author['screen_name'],
                    author['user_id'],
                    author['profile_image_url'],
                    data.get('views_count'),
                    data.get('url'),
                    json.dumps(data.get('media', []), ensure_ascii=False),
                    self._dump_record(data),
                    tweet_id
                ))
                updated = cursor.rowcount > 0
                if updated:
                    doc_id = cursor.execute('SELECT doc_id FROM tweets WHERE id = ?', (tweet_id,)).fetchone()[0]
                    self._index_media(cursor, doc_id, data)
                conn.commit()
            except Exception:
                conn.rollback()
                logger.exception('更新推文失败: %s', tweet_id)
                return False
            if updated:
                self._bump_version()
            return updated

    def close(self):
        """关闭全部连接。之后再次访问会自动重新打开；还原点替换数据库文件前依赖这里释放文件句柄"""
        with self._reader_cond:
            self._reader_generation += 1
            for reader in self._idle_readers:
                reader.conn.close()
            self._reader_count -= len(self._idle_readers)
            self._idle_readers = []
            # 等正在进行的查询归还连接（归还时会被关闭）
            deadline = time.monotonic() + 5
            while self._reader_count > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    logger.warning('关闭数据库时仍有 %d 个读连接未归还', self._reader_count)
                    break
                self._reader_cond.wait(timeout=remaining)
        with self._lock:
            if self._conn:
                self._conn.close()
                self._conn = None
        with self._watch_lock:
            if self._watch_conn:
                self._watch_conn.close()
                self._watch_conn = None
            self._last_data_version = None


class MigrationHelper:
    """数据迁移辅助类：从 TinyDB 迁移到 SQLite"""

    @staticmethod
    def migrate_from_tinydb(tinydb_path: str, sqlite_db: TweetDatabase,
                           progress_callback=None) -> tuple:
        """
        从 TinyDB 数据库迁移数据到 SQLite

        Args:
            tinydb_path: TinyDB 数据库文件路径
            sqlite_db: SQLite 数据库实例
            progress_callback: 进度回调函数 (current, total)

        Returns:
            (迁移成功数, 跳过数, 错误数)
        """
        try:
            # 动态导入 tinydb（仅在迁移时需要）
            from tinydb import TinyDB
        except ImportError:
            raise ImportError("TinyDB 未安装，无法进行数据迁移。请先安装: pip install tinydb")

        if not os.path.exists(tinydb_path):
            raise FileNotFoundError(f"TinyDB 数据库文件不存在: {tinydb_path}")

        # 打开 TinyDB 数据库
        old_db = TinyDB(tinydb_path)
        all_records = old_db.all()
        total = len(all_records)

        # 获取已存在的 id
        existing_ids = sqlite_db.get_all_ids()

        migrated = 0
        skipped = 0
        errors = 0

        for i, record in enumerate(all_records):
            try:
                tweet_id = record.get('id')

                if tweet_id and tweet_id not in existing_ids:
                    doc_id = sqlite_db.insert(record)
                    if doc_id > 0:
                        migrated += 1
                        existing_ids.add(tweet_id)
                    else:
                        skipped += 1
                else:
                    skipped += 1

            except Exception:
                errors += 1
                logger.exception('迁移记录时出错')

            # 进度回调
            if progress_callback and (i + 1) % 100 == 0:
                progress_callback(i + 1, total)

        # 最终进度回调
        if progress_callback:
            progress_callback(total, total)

        old_db.close()

        return (migrated, skipped, errors)

    @staticmethod
    def detect_tinydb_files(directory: str = None) -> List[str]:
        """
        检测目录中的 TinyDB 数据库文件

        Args:
            directory: 要检测的目录，默认为当前目录

        Returns:
            TinyDB 数据库文件路径列表
        """
        if directory is None:
            directory = os.getcwd()

        tinydb_files = []

        for file in os.listdir(directory):
            if file.endswith('.db'):
                file_path = os.path.join(directory, file)
                # 检查是否是 TinyDB 格式（JSON 格式）
                try:
                    with open(file_path, 'r', encoding='utf-8') as f:
                        content = f.read(100)  # 读取前100个字符
                        if content.strip().startswith('{'):
                            tinydb_files.append(file_path)
                except:
                    continue

        return tinydb_files


def get_db_extension(db_path: str) -> str:
    """
    获取数据库文件扩展名

    Args:
        db_path: 数据库文件路径

    Returns:
        文件扩展名（小写）
    """
    return os.path.splitext(db_path)[1].lower()


def is_sqlite_db(db_path: str) -> bool:
    """
    检查文件是否是 SQLite 数据库

    Args:
        db_path: 数据库文件路径

    Returns:
        是否是 SQLite 数据库
    """
    if not os.path.exists(db_path):
        return False

    try:
        with open(db_path, 'rb') as f:
            header = f.read(16)
            return header.startswith(b'SQLite format 3')
    except:
        return False


def is_tinydb_file(db_path: str) -> bool:
    """
    检查文件是否是 TinyDB 数据库（JSON 格式）

    Args:
        db_path: 数据库文件路径

    Returns:
        是否是 TinyDB 数据库
    """
    if not os.path.exists(db_path):
        return False

    try:
        with open(db_path, 'r', encoding='utf-8') as f:
            content = f.read(100)
            return content.strip().startswith('{')
    except:
        return False
