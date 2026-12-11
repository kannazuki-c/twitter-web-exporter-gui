# -*- coding: utf-8 -*-
"""把筛选结果打包成 zip：tweets.json（原始记录，可再次导入）+ media/ 下已下载的媒体文件

zip 边生成边发送，不在内存或磁盘上攒完整文件：媒体库有几十 GB，服务器内存只有 8 GB。
"""

import io
import json
import logging
import os
import time
import zipfile
from dataclasses import dataclass, field

from services.media_probe import is_partial_download_path

logger = logging.getLogger(__name__)

_CHUNK = 1024 * 1024
_RECORD_BATCH = 200


@dataclass
class ExportFile:
    arcname: str
    path: str
    size: int


@dataclass
class ExportPlan:
    doc_ids: list = field(default_factory=list)
    files: list = field(default_factory=list)  # [ExportFile]
    missing_media: int = 0  # 符合条件但还没下载到本地的媒体

    @property
    def media_bytes(self) -> int:
        return sum(f.size for f in self.files)

    def summary(self) -> dict:
        return {
            'tweets': len(self.doc_ids),
            'media': len(self.files),
            'media_bytes': self.media_bytes,
            'missing_media': self.missing_media,
        }


class _StreamSink(io.RawIOBase):
    """zipfile 的输出目标：只记录写入的字节，由生成器取走后发给客户端。不可 seek，zipfile 会改用数据描述符"""

    def __init__(self):
        super().__init__()
        self._chunks = []
        self._pos = 0

    def writable(self):
        return True

    def write(self, data):
        self._chunks.append(bytes(data))
        self._pos += len(data)
        return len(data)

    def tell(self):
        return self._pos

    def take(self) -> bytes:
        data = b''.join(self._chunks)
        self._chunks.clear()
        return data


def clean_record(record: dict) -> dict:
    """去掉数据库内部字段，得到与导入格式一致的记录"""
    return {k: v for k, v in record.items() if not k.startswith('_') and k != 'doc_id'}


class ExportService:
    def __init__(self, db, deleted_db, media_index, downloads):
        self.db = db
        self.deleted_db = deleted_db
        self.media_index = media_index
        self.downloads = downloads

    def _timeline_doc_ids(self, filters: dict, undownloaded: bool) -> list:
        rows = self.db.get_record_ids(exclude_db=self.deleted_db, **filters)
        if undownloaded:
            wanted = self.downloads.undownloaded_record_ids()
            rows = [row for row in rows if row[1] in wanted]
        return [doc_id for doc_id, _tweet_id in rows]

    def plan(self, mode: str, filters: dict, media_type: str = 'all', undownloaded: bool = False,
             include_media: bool = True) -> ExportPlan:
        """mode='timeline' 导出筛选出的推文及其全部媒体；mode='gallery' 导出筛选出的媒体及其所属推文"""
        if mode == 'gallery':
            def is_undownloaded(row: dict) -> bool:
                return not self.media_index.is_downloaded(row['media_id'], row['type'])

            rows, _total = self.db.query_media(
                page=1, per_page=1 << 31, media_type=media_type, exclude_db=self.deleted_db,
                keep=is_undownloaded if undownloaded else None, **filters
            )
            doc_ids = list(dict.fromkeys(row['doc_id'] for row in rows))
        else:
            doc_ids = self._timeline_doc_ids(filters, undownloaded)
            rows = self.db.get_media_by_doc_ids(doc_ids) if include_media else []

        plan = ExportPlan(doc_ids=doc_ids)
        if not include_media:
            return plan

        seen = set()
        for row in rows:
            media_id = row['media_id']
            if media_id in seen:
                continue
            seen.add(media_id)
            path = self.media_index.find(media_id) if self.media_index.is_downloaded(media_id, row['type']) else None
            if not path or is_partial_download_path(path):
                plan.missing_media += 1
                continue
            try:
                size = os.path.getsize(path)
            except OSError:
                plan.missing_media += 1
                continue
            plan.files.append(ExportFile(f'media/{os.path.basename(path)}', path, size))
        return plan

    def stream(self, plan: ExportPlan):
        """逐块产出 zip 内容"""
        sink = _StreamSink()
        with zipfile.ZipFile(sink, 'w', allowZip64=True) as zf:
            yield from self._write_tweets(zf, sink, plan.doc_ids)
            for item in plan.files:
                yield from self._write_file(zf, sink, item)
        yield sink.take()

    def _write_tweets(self, zf, sink, doc_ids):
        info = zipfile.ZipInfo('tweets.json', date_time=time.localtime()[:6])
        info.compress_type = zipfile.ZIP_DEFLATED
        with zf.open(info, 'w') as out:
            out.write(b'[')
            first = True
            for start in range(0, len(doc_ids), _RECORD_BATCH):
                for record in self.db.get_by_doc_ids(doc_ids[start:start + _RECORD_BATCH]):
                    text = json.dumps(clean_record(record), ensure_ascii=False, indent=2)
                    out.write((('\n' if first else ',\n') + text).encode('utf-8'))
                    first = False
                yield sink.take()
            out.write(b'\n]\n')
        yield sink.take()

    def _write_file(self, zf, sink, item: ExportFile):
        try:
            src = open(item.path, 'rb')
        except OSError as e:
            # 规划之后文件被删掉了：跳过，不中断整个下载
            logger.warning("导出时跳过无法读取的媒体: %s, 错误: %s", item.path, e)
            return
        with src:
            info = zipfile.ZipInfo.from_file(item.path, item.arcname, strict_timestamps=False)
            info.compress_type = zipfile.ZIP_STORED  # 图片和视频本身已压缩
            with zf.open(info, 'w', force_zip64=info.file_size > 0x7FFFFFFF) as out:
                while chunk := src.read(_CHUNK):
                    out.write(chunk)
                    yield sink.take()
        yield sink.take()

