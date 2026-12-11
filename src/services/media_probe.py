# -*- coding: utf-8 -*-
"""ffmpeg / ffprobe 的定位，以及 mp4 文件可播放性检测"""

import os
import shutil
import subprocess
import threading


def is_partial_download_path(file_path: str) -> bool:
    """判断是否为 aria2 临时文件路径"""
    lower_path = (file_path or '').lower()
    return lower_path.endswith('.aria2') or lower_path.endswith('.aira2')


def is_video_file(file_path: str) -> bool:
    """检查是否为支持的视频文件"""
    return os.path.splitext(file_path or '')[1].lower() in {'.mp4', '.webm', '.mov'}


class MediaProbe:
    def __init__(self):
        self.ffmpeg_path = shutil.which('ffmpeg')
        self.ffmpeg_error = '' if self.ffmpeg_path else 'ffmpeg not found'
        self._ffprobe_path = ''
        self._validity_cache = {}
        self._validity_lock = threading.Lock()

    def resolve_ffmpeg(self, refresh: bool = False) -> str:
        """解析 ffmpeg 路径"""
        if refresh or not self.ffmpeg_path:
            self.ffmpeg_path = shutil.which('ffmpeg')
        if not self.ffmpeg_path:
            self.ffmpeg_error = 'ffmpeg not found'
            return ''
        self.ffmpeg_error = ''
        return self.ffmpeg_path

    def resolve_ffprobe(self, refresh: bool = False) -> str:
        """解析 ffprobe 路径，用于校验 mp4 可播放性"""
        if refresh or not self._ffprobe_path:
            ffprobe_path = shutil.which('ffprobe') or ''
            if not ffprobe_path and self.ffmpeg_path:
                ffmpeg_dir = os.path.dirname(self.ffmpeg_path)
                candidate_name = 'ffprobe.exe' if os.name == 'nt' else 'ffprobe'
                candidate = os.path.join(ffmpeg_dir, candidate_name)
                if os.path.exists(candidate):
                    ffprobe_path = candidate
            self._ffprobe_path = ffprobe_path
        return self._ffprobe_path

    def is_playable_mp4(self, file_path: str) -> bool:
        """检查 mp4 是否可播放（优先 ffprobe，失败时回退到轻量结构检测）。"""
        file_path = str(file_path or '')
        if not file_path:
            return False
        if is_partial_download_path(file_path):
            return False
        if os.path.splitext(file_path)[1].lower() != '.mp4':
            return False
        if not os.path.isfile(file_path):
            return False

        try:
            stat = os.stat(file_path)
        except OSError:
            return False

        if stat.st_size <= 1024:
            return False

        cache_key = (file_path, stat.st_size, stat.st_mtime_ns)
        with self._validity_lock:
            if cache_key in self._validity_cache:
                return self._validity_cache[cache_key]
            stale_keys = [k for k in self._validity_cache.keys() if k[0] == file_path and k != cache_key]
            for stale_key in stale_keys:
                del self._validity_cache[stale_key]

        is_valid = False
        ffprobe_path = self.resolve_ffprobe(refresh=False)
        if ffprobe_path:
            try:
                probe_result = subprocess.run(
                    [
                        ffprobe_path,
                        '-v', 'error',
                        '-select_streams', 'v:0',
                        '-show_entries', 'stream=codec_type',
                        '-of', 'default=noprint_wrappers=1:nokey=1',
                        file_path
                    ],
                    capture_output=True,
                    text=True,
                    encoding='utf-8',
                    errors='ignore',
                    timeout=10,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)
                )
                if probe_result.returncode == 0 and 'video' in (probe_result.stdout or '').lower():
                    is_valid = True
            except Exception:
                is_valid = False

        if not is_valid:
            # ffprobe 不可用或检测失败时，回退到轻量检测：
            # 1) 头部应包含 ftyp；
            # 2) 文件头或尾部应包含 moov（多数可播放 mp4 均满足）。
            try:
                with open(file_path, 'rb') as f:
                    head = f.read(256 * 1024)
                    if b'ftyp' in head:
                        if b'moov' in head:
                            is_valid = True
                        else:
                            tail_size = min(stat.st_size, 2 * 1024 * 1024)
                            if tail_size > 0:
                                f.seek(stat.st_size - tail_size)
                                tail = f.read(tail_size)
                                if b'moov' in tail:
                                    is_valid = True
            except OSError:
                is_valid = False

        with self._validity_lock:
            self._validity_cache[cache_key] = is_valid
            if len(self._validity_cache) > 4096:
                # 控制缓存体积，避免长期运行占用过多内存
                self._validity_cache.clear()
        return is_valid
