# -*- coding: utf-8 -*-
"""
磁盘文件索引：媒体目录和头像目录

查询全部走内存字典。重建时先在局部变量里构建，完成后一次性替换，
这样并发请求不会看到半空的索引。
"""

import os
import time

from tweet_utils import build_media_index, is_downloaded_file

_PROFILE_IMAGE_EXTS = {'.jpg', '.jpeg', '.png', '.gif', '.webp'}


def scan_disk_usage(root: str) -> dict:
    """统计目录下的文件数和总大小。用 scandir：Windows 上大小随目录项一起返回，不用逐个 stat"""
    files = 0
    size = 0
    stack = [root]
    while stack:
        try:
            entries = os.scandir(stack.pop())
        except OSError:
            continue
        with entries:
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(entry.path)
                    elif entry.is_file(follow_symlinks=False):
                        files += 1
                        size += entry.stat(follow_symlinks=False).st_size
                except OSError:
                    continue
    return {'files': files, 'bytes': size}


class MediaIndex:
    """媒体目录索引：{主文件名: 完整路径}"""

    # 磁盘占用的缓存时间（秒）：仪表盘刷新时不必每次都遍历媒体库
    _DISK_USAGE_TTL = 300

    def __init__(self, media_path: str):
        self.media_path = media_path
        self.ready = False  # 至少完成过一次构建
        self.building = False
        self._index = None
        self._disk_usage = None
        self._disk_usage_at = 0.0

    def build(self):
        self.building = True
        # 已有旧索引时继续对外提供服务，只有首次构建才标记为未就绪
        if self._index is None:
            self.ready = False
        try:
            self._index = build_media_index(self.media_path)
        finally:
            self.building = False
            self.ready = True

    def refresh(self):
        self.build()

    def reset(self):
        """清空索引，下次使用时重新构建"""
        self._index = None
        self.ready = False
        self.building = False

    def find(self, stem: str):
        """按主文件名查找文件路径，找不到返回 None"""
        if self._index is None:
            self.build()
        return self._index.get(stem) if self._index else None

    def entries(self) -> dict:
        """当前索引内容；尚未构建时为空（不会触发构建）"""
        return self._index or {}

    def add(self, stem: str, path: str):
        """下载完成时增量登记，不需要重新扫描整个目录"""
        index = self._index
        if index is not None and stem not in index:
            index[stem] = path

    def discard(self, stem: str):
        index = self._index
        if index:
            index.pop(stem, None)

    def is_downloaded(self, identifier: str, media_type: str) -> bool:
        """按媒体 ID 判断是否已下载。

        只做轻量检查（存在、非空、后缀正确），不调用 ffprobe。
        可播放性由完整性检查和下载完成校验负责，避免打开下载弹窗时扫遍整个视频库。
        """
        identifier = (identifier or '').strip()
        if not identifier:
            return False

        file_path = self.find(identifier)
        if not file_path:
            return False
        if is_downloaded_file(file_path, media_type):
            return True
        # 文件已被外部删除时顺带清掉索引条目，下次直接判为未下载
        if not os.path.exists(file_path):
            index = self._index
            if index and index.get(identifier) == file_path:
                index.pop(identifier, None)
        return False

    def disk_usage(self) -> dict:
        now = time.monotonic()
        if self._disk_usage is None or now - self._disk_usage_at > self._DISK_USAGE_TTL:
            usage = scan_disk_usage(self.media_path) if self.media_path else {'files': 0, 'bytes': 0}
            self._disk_usage = usage
            self._disk_usage_at = now
        return self._disk_usage


class ProfileImageIndex:
    """本地头像索引：{user_id: 文件路径}（文件名就是 user_id）"""

    def __init__(self, directory: str):
        self.directory = directory
        self._index = None

    def build(self):
        index = {}
        if self.directory and os.path.exists(self.directory):
            for file in os.listdir(self.directory):
                stem, ext = os.path.splitext(file)
                if ext.lower() in _PROFILE_IMAGE_EXTS:
                    index[stem] = os.path.join(self.directory, file)
        self._index = index

    def find(self, user_id: str):
        if self._index is None:
            self.build()
        return self._index.get(user_id)
