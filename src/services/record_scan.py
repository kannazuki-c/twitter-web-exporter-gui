# -*- coding: utf-8 -*-
"""
数据库记录窗口的数据来源：统计每条推文的媒体下载状态

不依赖 Qt，也不解析 raw_data：展示字段和媒体都有独立的列或表，全库扫描不需要把几百 MB 的
JSON 读进内存。结果只保留界面要显示的内容，完整记录在用户点开时再单独读取。
"""

from dataclasses import dataclass, field
from typing import Callable, List, Optional

from tweet_utils import build_media_index, is_downloaded_file

STATUS_NO_MEDIA = 'no_media'
STATUS_DOWNLOADED = 'downloaded'
STATUS_MISSING = 'missing'


@dataclass(slots=True)
class RecordRow:
    doc_id: int
    tweet_id: str
    created_at: str
    full_text: str
    author: str
    views: str
    url: str
    status: str = STATUS_NO_MEDIA
    photo_count: int = 0
    video_count: int = 0
    # 只记录本地缺失的媒体，已下载的不需要再用到
    missing_photos: List[dict] = field(default_factory=list)
    missing_videos: List[dict] = field(default_factory=list)


@dataclass(slots=True)
class ScanResult:
    rows: List[RecordRow]
    photo_total: int = 0
    video_total: int = 0
    media_file_count: int = 0

    @property
    def missing_rows(self) -> List[RecordRow]:
        return [row for row in self.rows if row.status == STATUS_MISSING]


def _download_task(media: dict) -> dict:
    is_photo = media['type'] == 'photo'
    return {
        'url': media['url'],
        'file_name': media['media_id'] + ('.jpg' if is_photo else '.mp4'),
        'idr': media['media_id'],
        'file_type': media['type'],
        'record_id': media['record_id'],
    }


def scan_records(db, media_path: str, should_stop: Optional[Callable[[], bool]] = None) -> Optional[ScanResult]:
    """扫描全库，最新推文在前。同一媒体只算在最新的那条推文上。

    :param should_stop: 返回 True 时放弃本次扫描并返回 None
    """
    def stopped() -> bool:
        return should_stop is not None and should_stop()

    index = build_media_index(media_path, should_stop)
    if stopped():
        return None

    rows = [
        RecordRow(doc_id, str(tweet_id), created_at or '', full_text or '', name or '',
                  '' if views is None else str(views), url or '')
        for doc_id, tweet_id, created_at, full_text, name, views, url in db.list_record_summaries()
    ]
    if stopped():
        return None

    by_id = {row.tweet_id: row for row in rows}
    seen = {'photo': set(), 'video': set()}
    has_missing = set()
    for media in db.iter_media():
        media_id = media['media_id']
        media_type = media['type']
        if media_id in seen[media_type]:
            continue
        seen[media_type].add(media_id)
        row = by_id.get(media['record_id'])
        if row is None:
            continue

        is_photo = media_type == 'photo'
        if is_photo:
            row.photo_count += 1
        else:
            row.video_count += 1
        if not is_downloaded_file(index.get(media_id, ''), media_type):
            has_missing.add(row.tweet_id)
            (row.missing_photos if is_photo else row.missing_videos).append(_download_task(media))
        if stopped():
            return None

    for row in rows:
        if row.tweet_id in has_missing:
            row.status = STATUS_MISSING
        elif row.photo_count or row.video_count:
            row.status = STATUS_DOWNLOADED

    return ScanResult(rows, len(seen['photo']), len(seen['video']), len(index))
