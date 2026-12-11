# -*- coding: utf-8 -*-
"""媒体完整性检查（设置里的手动检查，区别于“是否已下载”）"""

import logging
import os
import subprocess
import threading
from datetime import datetime

logger = logging.getLogger(__name__)

# 允许的媒体后缀（与媒体索引保持一致）
_MEDIA_EXTS = {'.jpg', '.jpeg', '.png', '.gif', '.webp', '.mp4', '.webm', '.mov'}
_IMAGE_EXTS = {'.jpg', '.jpeg', '.png', '.gif', '.webp'}
_VIDEO_EXTS = {'.mp4', '.webm', '.mov'}
_ARIA2_EXTS = {'.aria2', '.aira2'}


class IntegrityService:
    def __init__(self, media_path, thumbnail_dir, media_index, probe, jobs):
        self.media_path = media_path
        self.thumbnail_dir = thumbnail_dir
        self.media_index = media_index
        self.probe = probe
        self._jobs = jobs
        self.job = jobs.job('integrity')  # state: idle, running, completed, cancelled, error
        self._mode = ''
        self._failed_items = []
        self._thread = None
        self._active_processes = {}
        self._worker_count = 1
        self._file_index = {}
        jobs.register('integrity', self.status)

    def _popen_kwargs(self) -> dict:
        """构建 ffprobe 子进程参数（Windows 下隐藏控制台窗口）"""
        popen_kwargs = {
            'stdout': subprocess.PIPE,
            'stderr': subprocess.PIPE,
            'stdin': subprocess.DEVNULL,
            'text': True,
            'encoding': 'utf-8',
            'errors': 'ignore'
        }
        if os.name == 'nt':
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = subprocess.SW_HIDE
            popen_kwargs['startupinfo'] = startupinfo
            create_no_window = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            if create_no_window:
                popen_kwargs['creationflags'] = create_no_window
        return popen_kwargs

    def _is_path_under_dir(self, path: str, root: str) -> bool:
        """判断 path 是否位于 root 目录内（含自身）"""
        if not path or not root:
            return False
        try:
            real_path = os.path.normcase(os.path.realpath(path))
            real_root = os.path.normcase(os.path.realpath(root))
        except OSError:
            return False
        if real_path == real_root:
            return True
        prefix = real_root if real_root.endswith(os.sep) else real_root + os.sep
        return real_path.startswith(prefix)

    def _rel_path(self, file_path: str) -> str:
        """媒体目录下的相对路径（统一用 /）"""
        try:
            rel = os.path.relpath(file_path, self.media_path)
        except ValueError:
            return os.path.basename(file_path)
        if rel.startswith('..'):
            return os.path.basename(file_path)
        return rel.replace('\\', '/')

    def _make_item(self, file_path: str, reason: str) -> dict:
        """构造不合格项"""
        size = 0
        mtime = 0
        try:
            stat_result = os.stat(file_path)
            size = int(stat_result.st_size)
            mtime = float(stat_result.st_mtime)
        except OSError:
            pass
        mtime_text = ''
        if mtime > 0:
            try:
                mtime_text = datetime.fromtimestamp(mtime).strftime('%Y-%m-%d %H:%M:%S')
            except (OverflowError, OSError, ValueError):
                mtime_text = ''
        return {
            'rel_path': self._rel_path(file_path),
            'name': os.path.basename(file_path),
            'mtime': int(mtime) if mtime > 0 else 0,
            'mtime_text': mtime_text,
            'size': size,
            'reason': reason
        }

    def _detect_worker_count(self, mode: str) -> int:
        """完整性检查并发数：快速检查偏磁盘，深度检查用 ffprobe"""
        cpu_count = os.cpu_count() or 2
        if mode == 'quick':
            return min(4, max(1, cpu_count // 2 or 1))
        if cpu_count <= 2:
            return 1
        if cpu_count <= 4:
            return 2
        if cpu_count <= 8:
            return 4
        return min(8, max(4, cpu_count // 2))

    def _split_chunks(self, items: list, worker_count: int) -> list[list]:
        """把文件列表均分给 worker"""
        if not items:
            return []
        count = min(max(1, worker_count), len(items))
        chunks = [[] for _ in range(count)]
        for index, item in enumerate(items):
            chunks[index % count].append(item)
        return [chunk for chunk in chunks if chunk]

    def _collect_targets(self) -> list[str]:
        """收集待检查文件：媒体文件 + 全部 .aria2 控制文件，排除 thumbs 目录"""
        targets = []
        media_index = {}
        if not self.media_path or not os.path.isdir(self.media_path):
            self._file_index = {}
            return targets

        thumbs_root = ''
        if self.thumbnail_dir and os.path.isdir(self.thumbnail_dir):
            try:
                thumbs_root = os.path.normcase(os.path.realpath(self.thumbnail_dir))
            except OSError:
                thumbs_root = ''

        for root, dirs, files in os.walk(self.media_path):
            if self.job.cancel_event.is_set():
                self._file_index = {}
                return []
            if thumbs_root:
                kept_dirs = []
                for name in dirs:
                    try:
                        real_dir = os.path.normcase(os.path.realpath(os.path.join(root, name)))
                    except OSError:
                        kept_dirs.append(name)
                        continue
                    if real_dir != thumbs_root:
                        kept_dirs.append(name)
                dirs[:] = kept_dirs
                try:
                    real_root = os.path.normcase(os.path.realpath(root))
                except OSError:
                    real_root = os.path.normcase(root)
                thumbs_prefix = thumbs_root if thumbs_root.endswith(os.sep) else thumbs_root + os.sep
                if real_root == thumbs_root or real_root.startswith(thumbs_prefix):
                    continue

            for name in files:
                full_path = os.path.join(root, name)
                ext = os.path.splitext(name)[1].lower()
                if ext in _ARIA2_EXTS:
                    # .aria2 单独作为残留控制文件列出，不因此把旁边的媒体判为未完成
                    targets.append(full_path)
                    continue
                if ext in _MEDIA_EXTS:
                    targets.append(full_path)
                    stem = os.path.splitext(name)[0]
                    media_index.setdefault(stem, []).append(full_path)
        self._file_index = media_index
        return targets

    def _quick_check_file(self, file_path: str) -> str:
        """快速检查：控制文件单独标记；媒体只看后缀和非空，不因存在 .aria2 而判失败。"""
        ext = os.path.splitext(file_path)[1].lower()
        if ext in _ARIA2_EXTS:
            return 'aria2_control'
        if not os.path.isfile(file_path):
            return 'not_a_file'
        if ext not in _MEDIA_EXTS:
            return 'invalid_extension'
        try:
            size = os.path.getsize(file_path)
        except OSError:
            return 'unreadable'
        if size <= 0:
            return 'empty_file'
        return ''

    def _companion_media_path_for_aria2(self, aria2_path: str) -> str:
        """从 .aria2 控制文件解析同目录同名媒体路径（如 foo.mp4.aria2 → foo.mp4）"""
        ext = os.path.splitext(aria2_path)[1].lower()
        if ext not in _ARIA2_EXTS:
            return ''
        companion = aria2_path[:-len(ext)]
        if not companion:
            return ''
        companion_ext = os.path.splitext(companion)[1].lower()
        if companion_ext not in _MEDIA_EXTS:
            return ''
        return companion

    def _companion_stem_for_aria2(self, aria2_path: str) -> str:
        """控制文件对应的媒体主文件名（不含后缀）"""
        same_dir = self._companion_media_path_for_aria2(aria2_path)
        if same_dir:
            return os.path.splitext(os.path.basename(same_dir))[0]
        return ''

    def _lookup_companions_for_aria2(self, aria2_path: str) -> list[str]:
        """查找同名媒体：先看旁边，再在整个媒体库按主文件名匹配（跨批次目录）。"""
        candidates = []
        seen = set()

        def add(path: str):
            if not path:
                return
            try:
                if not os.path.isfile(path):
                    return
                real = os.path.normcase(os.path.realpath(path))
            except OSError:
                return
            if real in seen:
                return
            seen.add(real)
            candidates.append(path)

        add(self._companion_media_path_for_aria2(aria2_path))
        stem = self._companion_stem_for_aria2(aria2_path)
        if stem:
            for path in self._file_index.get(stem, ()):
                add(path)
                if len(candidates) >= 12:
                    break
        return candidates

    def _append_failed_item(self, job_id: int, file_path: str, reason: str):
        """追加不合格项，按相对路径去重"""
        item = self._make_item(file_path, reason)
        rel_path = item.get('rel_path')
        with self.job.changing():
            if job_id != self.job.id:
                return
            for existing in self._failed_items:
                if existing.get('rel_path') == rel_path:
                    return
            self._failed_items.append(item)

    def _check_image_header(self, file_path: str, ext: str) -> str:
        """用文件头魔数判断图片是否像有效媒体"""
        try:
            with open(file_path, 'rb') as handle:
                head = handle.read(16)
        except OSError:
            return 'unreadable'
        if ext in ('.jpg', '.jpeg'):
            if not head.startswith(b'\xff\xd8\xff'):
                return 'image_header_invalid'
        elif ext == '.png':
            if not head.startswith(b'\x89PNG\r\n\x1a\n'):
                return 'image_header_invalid'
        elif ext == '.gif':
            if not (head.startswith(b'GIF87a') or head.startswith(b'GIF89a')):
                return 'image_header_invalid'
        elif ext == '.webp':
            if len(head) < 12 or head[:4] != b'RIFF' or head[8:12] != b'WEBP':
                return 'image_header_invalid'
        return ''

    def _ffprobe_check_video(self, file_path: str, worker_id: int) -> str:
        """用 ffprobe 检查视频是否含可识别视频流。返回不合格原因码。"""
        ffprobe_path = self.probe.resolve_ffprobe(refresh=False)
        if not ffprobe_path:
            return 'ffprobe_missing'

        command = [
            ffprobe_path,
            '-v', 'error',
            '-select_streams', 'v:0',
            '-show_entries', 'stream=codec_type',
            '-of', 'default=noprint_wrappers=1:nokey=1',
            file_path
        ]
        process = None
        try:
            process = subprocess.Popen(command, **self._popen_kwargs())
            with self.job.lock:
                self._active_processes[worker_id] = process
            stdout_text, _stderr_text = process.communicate(timeout=12)
            if self.job.cancel_event.is_set():
                return ''
            if process.returncode == 0 and 'video' in (stdout_text or '').lower():
                return ''
            return 'video_unplayable'
        except subprocess.TimeoutExpired:
            if process:
                try:
                    process.kill()
                except Exception:
                    pass
            if self.job.cancel_event.is_set():
                return ''
            return 'ffprobe_timeout'
        except Exception:
            if self.job.cancel_event.is_set():
                return ''
            return 'ffprobe_error'
        finally:
            with self.job.lock:
                if self._active_processes.get(worker_id) is process:
                    self._active_processes.pop(worker_id, None)

    def _deep_check_file(self, file_path: str, worker_id: int) -> str:
        """深度检查：先走快速规则，再校验图片头或 ffprobe 视频流"""
        reason = self._quick_check_file(file_path)
        if reason:
            return reason
        ext = os.path.splitext(file_path)[1].lower()
        if ext in _IMAGE_EXTS:
            return self._check_image_header(file_path, ext)
        if ext in _VIDEO_EXTS:
            return self._ffprobe_check_video(file_path, worker_id)
        return 'invalid_extension'

    def _worker_loop(self, job_id: int, mode: str, worker_id: int, files: list[str]):
        """单个完整性检查 worker"""
        for file_path in files:
            if self.job.cancel_event.is_set():
                return
            ext = os.path.splitext(file_path)[1].lower()
            if ext in _ARIA2_EXTS:
                candidates = self._lookup_companions_for_aria2(file_path)
                any_playable = False
                failed_companions = []
                for companion_path in candidates:
                    if self.job.cancel_event.is_set():
                        return
                    companion_reason = self._deep_check_file(companion_path, worker_id)
                    if not companion_reason:
                        any_playable = True
                    elif companion_reason != 'ffprobe_missing':
                        failed_companions.append((companion_path, companion_reason))
                if self.job.cancel_event.is_set():
                    return
                aria2_reason = 'aria2_leftover' if any_playable else 'aria2_no_playable'
                with self.job.changing():
                    if job_id != self.job.id:
                        return
                    self.job.completed += 1
                self._append_failed_item(job_id, file_path, aria2_reason)
                # 只把检查未通过的副本列入删除；可播放的同名文件（可能在别的批次目录）不删
                for companion_path, companion_reason in failed_companions:
                    self._append_failed_item(job_id, companion_path, companion_reason)
                continue

            if mode == 'deep':
                reason = self._deep_check_file(file_path, worker_id)
            else:
                reason = self._quick_check_file(file_path)
            if self.job.cancel_event.is_set():
                return
            with self.job.changing():
                if job_id != self.job.id:
                    return
                self.job.completed += 1
            if reason:
                self._append_failed_item(job_id, file_path, reason)

    def _run(self, job_id: int, mode: str):
        """完整性检查后台任务"""
        try:
            targets = self._collect_targets()
            with self.job.changing():
                if job_id != self.job.id:
                    return
                if self.job.cancel_event.is_set():
                    self.job.finish('cancelled', message='')
                    return
                self.job.total = len(targets)
                worker_count = self._worker_count

            chunks = self._split_chunks(targets, worker_count)
            workers = []
            for index, chunk in enumerate(chunks):
                thread = threading.Thread(
                    target=self._worker_loop,
                    args=(job_id, mode, index, chunk),
                    daemon=True,
                    name=f'integrity-worker-{index}'
                )
                workers.append(thread)
                thread.start()
            for thread in workers:
                thread.join()

            with self.job.changing():
                if job_id != self.job.id:
                    return
                self.job.finish('cancelled' if self.job.cancel_event.is_set() else 'completed', message='')
        except Exception as exc:
            with self.job.changing():
                if job_id != self.job.id:
                    return
                self.job.finish('error', error=str(exc))

    def status(self) -> dict:
        """获取媒体完整性检查状态"""
        with self.job.lock:
            items = list(self._failed_items)
            return {
                'state': self.job.state,
                'mode': self._mode,
                'total': self.job.total,
                'checked': self.job.completed,
                'failed': len(items),
                'items': items,
                'message': self.job.message,
                'error': self.job.error,
                'worker_count': self._worker_count,
                'ffprobe_available': bool(self.probe.resolve_ffprobe(refresh=False))
            }

    def start(self, mode: str) -> tuple:
        """启动完整性检查。成功返回 (True, '')，失败返回 (False, error_code)。"""
        mode = str(mode or '').strip().lower()
        if mode not in ('quick', 'deep'):
            return False, 'invalid_mode'

        with self.job.lock:
            if self.job.state == 'running':
                return False, 'busy'
            if not self.media_path or not os.path.isdir(self.media_path):
                return False, 'no_media_dir'
            # 快速模式遇到 .aria2 时也会深度检查同名媒体，尽量解析 ffprobe；仅深度模式强制要求
            ffprobe_path = self.probe.resolve_ffprobe(refresh=True)
            if mode == 'deep' and not ffprobe_path:
                return False, 'ffprobe_missing'

            job_id = self.job.begin('running')
            self._mode = mode
            self._failed_items = []
            self._worker_count = self._detect_worker_count(mode)
            self._active_processes = {}

        self._thread = self._jobs.submit(self.job, self._run, job_id, mode, name='media-integrity')
        return True, ''

    def _terminate_processes(self):
        """终止正在运行的 ffprobe 进程"""
        with self.job.lock:
            processes = list(self._active_processes.values())
        for process in processes:
            if not process or process.poll() is not None:
                continue
            try:
                process.kill()
            except Exception:
                pass

    def cancel(self) -> tuple:
        """取消正在运行的完整性检查"""
        with self.job.changing():
            if self.job.state != 'running':
                return False, 'not_running'
            self.job.request_cancel()
        self._terminate_processes()
        return True, ''

    def _resolve_delete_path(self, rel_path: str) -> tuple:
        """把前端传来的相对路径解析成媒体目录内的绝对路径。失败返回 (None, error_code)。"""
        rel = str(rel_path or '').replace('\\', '/').strip()
        if not rel or rel.startswith('/'):
            return None, 'invalid_path'
        parts = [part for part in rel.split('/') if part]
        if not parts or any(part == '..' for part in parts):
            return None, 'invalid_path'
        abs_path = os.path.realpath(os.path.join(self.media_path, *parts))
        if not self._is_path_under_dir(abs_path, self.media_path):
            return None, 'outside_media_path'
        if self.thumbnail_dir and self._is_path_under_dir(abs_path, self.thumbnail_dir):
            return None, 'outside_media_path'
        return abs_path, ''

    def delete_files(self, rel_paths) -> dict:
        """删除选中的不合格文件，并清掉旁边的 .aria2；不删除推文记录。"""
        with self.job.lock:
            if self.job.state == 'running':
                return {
                    'success': False,
                    'error_code': 'busy',
                    'deleted': 0,
                    'failed_deletes': []
                }

        if not isinstance(rel_paths, (list, tuple)):
            return {
                'success': False,
                'error_code': 'invalid_path',
                'deleted': 0,
                'failed_deletes': []
            }

        deleted_rels = []
        failed_deletes = []
        seen = set()
        for rel_path in rel_paths:
            abs_path, error_code = self._resolve_delete_path(rel_path)
            rel_key = str(rel_path or '').replace('\\', '/')
            if rel_key in seen:
                continue
            seen.add(rel_key)
            if error_code:
                failed_deletes.append({'rel_path': rel_key, 'error_code': error_code})
                continue
            try:
                ext = os.path.splitext(abs_path)[1].lower()
                is_aria2 = ext in _ARIA2_EXTS
                if os.path.isfile(abs_path):
                    os.remove(abs_path)
                # 删除媒体时顺带清 sidecar；删除 .aria2 本身时绝不能动旁边的媒体文件
                if not is_aria2:
                    for aria_ext in ('.aria2', '.aira2'):
                        sidecar = abs_path + aria_ext
                        if os.path.isfile(sidecar) and self._is_path_under_dir(sidecar, self.media_path):
                            os.remove(sidecar)
                deleted_rels.append(self._rel_path(abs_path))
            except OSError:
                failed_deletes.append({'rel_path': rel_key, 'error_code': 'delete_failed'})

        try:
            self.media_index.refresh()
        except Exception:
            pass

        deleted_set = set(deleted_rels)
        with self.job.changing():
            self._failed_items = [
                item for item in self._failed_items
                if item.get('rel_path') not in deleted_set
            ]

        return {
            'success': True,
            'error_code': '',
            'deleted': len(deleted_rels),
            'failed_deletes': failed_deletes
        }

    def shutdown(self):
        """关闭服务器时停止完整性检查"""
        self.job.cancel_event.set()
        self._terminate_processes()
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=3.0)
