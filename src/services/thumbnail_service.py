# -*- coding: utf-8 -*-
"""
视频缩略图：常驻 worker 线程从队列取任务，调用 ffmpeg 生成封面

worker 是长期运行的线程池，队列和任务表用自己的条件变量保护；
状态变化通过 JobManager 通知事件流。
"""

import logging
import os
import re
import subprocess
import threading
import time

from services.media_probe import is_video_file

logger = logging.getLogger(__name__)


class ThumbnailService:
    def __init__(self, db, deleted_db, media_path, media_index, probe, jobs):
        self.db = db
        self.deleted_db = deleted_db
        self.media_index = media_index
        self.probe = probe
        self._jobs = jobs
        self.thumbnail_dir = os.path.join(media_path, 'thumbs') if media_path else None
        self._lock = threading.Lock()
        self._condition = threading.Condition(self._lock)
        self._state = 'idle'  # idle, running, paused, stopped, completed, error
        self._message = ''
        self._tasks = {}  # {video_id: {video_id, video_path, thumb_path, status, error}}
        self._queue = []  # video_id 队列
        self._processing = {}  # {worker_id: video_id}
        self._worker_threads = []
        self._worker_id_seq = 0
        self._shutting_down = False
        self._active_processes = {}  # {worker_id: subprocess.Popen}
        self._max_height = 720
        self._snapshot_time = 0.0
        self._worker_count = self._detect_worker_count()
        jobs.register('thumbnail', self.status)

    def _touch(self):
        self._snapshot_time = time.time()
        self._jobs.notify('thumbnail')

    def _get_total_memory_gb(self) -> float:
        """获取系统总内存（GB），失败返回 0"""
        try:
            if os.name == 'nt':
                import ctypes

                class MEMORYSTATUSEX(ctypes.Structure):
                    _fields_ = [
                        ('dwLength', ctypes.c_ulong),
                        ('dwMemoryLoad', ctypes.c_ulong),
                        ('ullTotalPhys', ctypes.c_ulonglong),
                        ('ullAvailPhys', ctypes.c_ulonglong),
                        ('ullTotalPageFile', ctypes.c_ulonglong),
                        ('ullAvailPageFile', ctypes.c_ulonglong),
                        ('ullTotalVirtual', ctypes.c_ulonglong),
                        ('ullAvailVirtual', ctypes.c_ulonglong),
                        ('ullAvailExtendedVirtual', ctypes.c_ulonglong),
                    ]

                status = MEMORYSTATUSEX()
                status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
                if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                    return float(status.ullTotalPhys) / (1024 ** 3)
                return 0.0

            if hasattr(os, 'sysconf'):
                page_size = os.sysconf('SC_PAGE_SIZE')
                phys_pages = os.sysconf('SC_PHYS_PAGES')
                if page_size > 0 and phys_pages > 0:
                    return float(page_size * phys_pages) / (1024 ** 3)
        except Exception:
            pass
        return 0.0

    def _detect_worker_count(self) -> int:
        """根据硬件自动检测缩略图 worker 数"""
        cpu_count = os.cpu_count() or 2
        if cpu_count <= 2:
            by_cpu = 1
        elif cpu_count <= 4:
            by_cpu = 2
        elif cpu_count <= 8:
            by_cpu = 4
        elif cpu_count <= 12:
            by_cpu = 6
        else:
            by_cpu = 8

        total_mem_gb = self._get_total_memory_gb()
        if total_mem_gb > 0:
            # 经验值：每个 ffmpeg worker 预留约 1.5GB，避免低内存设备抖动
            by_mem = max(1, int(total_mem_gb / 1.5))
            worker_count = min(by_cpu, by_mem)
        else:
            worker_count = by_cpu

        # 最小 1，最大 12，兼顾稳定性与收益
        return max(1, min(12, worker_count))

    def ensure_workers(self):
        """确保缩略图后台线程已启动"""
        with self._lock:
            alive_threads = [t for t in self._worker_threads if t and t.is_alive()]
            self._worker_threads = alive_threads
            missing = self._worker_count - len(alive_threads)
            if missing <= 0:
                return

            self._shutting_down = False
            for _ in range(missing):
                worker_id = self._worker_id_seq
                self._worker_id_seq += 1
                thread = threading.Thread(
                    target=self._worker_loop,
                    args=(worker_id,),
                    daemon=True,
                    name=f'thumbnail-worker-{worker_id}'
                )
                self._worker_threads.append(thread)
                thread.start()

    def shutdown(self):
        """停止缩略图后台线程"""
        with self._condition:
            self._shutting_down = True
            self._condition.notify_all()

        self._terminate_process()
        for thread in list(self._worker_threads):
            if thread and thread.is_alive():
                thread.join(timeout=2.0)
        self._worker_threads = []
        with self._lock:
            self._processing = {}
            self._active_processes = {}
            self._worker_id_seq = 0

    def _normalize_video_id(self, video_id: str) -> str:
        """规范化视频 ID"""
        video_id = (video_id or '').strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]+", video_id):
            return ''
        return video_id

    def thumbnail_path(self, video_id: str) -> str:
        """获取视频缩略图文件路径"""
        video_id = self._normalize_video_id(video_id)
        if not video_id or not self.thumbnail_dir:
            return ''
        return os.path.join(self.thumbnail_dir, f"{video_id}_thumb.jpg")

    def thumbnail_url(self, video_id: str) -> str:
        """获取视频缩略图访问 URL"""
        video_id = self._normalize_video_id(video_id)
        if not video_id:
            return ''
        return f"/thumbs/{video_id}.jpg"

    def _enqueue(self, video_id: str, auto_start: bool = True, force: bool = False) -> bool:
        """入队单个视频缩略图任务"""
        video_id = self._normalize_video_id(video_id)
        if not video_id:
            return False

        thumb_path = self.thumbnail_path(video_id)
        if not thumb_path:
            return False

        if force and os.path.exists(thumb_path):
            try:
                os.remove(thumb_path)
            except OSError:
                pass

        video_path = self.media_index.find(video_id)
        if video_path and not is_video_file(video_path):
            video_path = ''

        thumb_exists = os.path.exists(thumb_path)

        if not thumb_exists and not video_path:
            return False

        with self._condition:
            task = self._tasks.get(video_id)
            if not task:
                task = {
                    'video_id': video_id,
                    'video_path': video_path,
                    'thumb_path': thumb_path,
                    'status': 'queued',
                    'error': ''
                }
                self._tasks[video_id] = task
            else:
                if video_path:
                    task['video_path'] = video_path
                task['thumb_path'] = thumb_path
                task['error'] = ''

            if thumb_exists and not force:
                task['status'] = 'completed'
                if video_id in self._queue:
                    self._queue = [v for v in self._queue if v != video_id]
                return False

            if task.get('status') == 'processing':
                return False

            task['status'] = 'queued'
            if video_id not in self._queue:
                self._queue.append(video_id)

            if auto_start and self._state in {'idle', 'completed', 'stopped', 'error'}:
                self._state = 'running'
                self._message = f'Thumbnail tasks running ({self._worker_count} workers)'

            self._condition.notify_all()
            return True

    def maybe_enqueue(self, video_id: str):
        """渲染/下载完成时按需补缩略图：已有任务（含失败的）不重复入队，用户停止或暂停时不自动启动"""
        if video_id in self._tasks:
            return
        thumb_path = self.thumbnail_path(video_id)
        if not thumb_path or os.path.exists(thumb_path):
            return
        auto_start = self._state not in ('stopped', 'paused')
        self._enqueue(video_id, auto_start=auto_start)

    def _collect_all_video_ids(self) -> list:
        """从 media 表收集全部视频 ID（含引用推文）"""
        results = []
        seen = set()
        for row in self.db.iter_media(exclude_db=self.deleted_db):
            if row['type'] != 'video':
                continue
            video_id = self._normalize_video_id(row['media_id'])
            if video_id and video_id not in seen:
                seen.add(video_id)
                results.append(video_id)
        return results

    def _enqueue_missing(self, force: bool = False) -> dict:
        """批量扫描并入队缺失的缩略图任务"""
        video_ids = self._collect_all_video_ids()
        enqueued = 0
        for video_id in video_ids:
            if self._enqueue(video_id, auto_start=False, force=force):
                enqueued += 1
        return {
            'scanned': len(video_ids),
            'enqueued': enqueued
        }

    def _terminate_process(self, worker_id: int | None = None):
        """终止 ffmpeg 进程；worker_id=None 表示全部终止"""
        with self._lock:
            if worker_id is None:
                targets = list(self._active_processes.values())
            else:
                process = self._active_processes.get(worker_id)
                targets = [process] if process else []

        for process in targets:
            if not process:
                continue
            if process.poll() is not None:
                continue
            try:
                process.terminate()
                process.wait(timeout=2.0)
            except Exception:
                try:
                    process.kill()
                except Exception:
                    pass

    def _worker_loop(self, worker_id: int):
        """缩略图后台工作线程（支持多 worker 并行）"""
        while True:
            with self._condition:
                while True:
                    if self._shutting_down:
                        return

                    if self._state != 'running':
                        self._condition.wait(timeout=0.5)
                        continue

                    if not self._queue:
                        if not self._processing:
                            self._state = 'completed'
                            self._message = 'All thumbnail tasks completed'
                            self._touch()
                        self._condition.wait(timeout=0.5)
                        continue

                    video_id = self._queue.pop(0)
                    task = self._tasks.get(video_id)
                    if not task:
                        continue
                    if task.get('status') != 'queued':
                        continue

                    task['status'] = 'processing'
                    task['error'] = ''
                    self._processing[worker_id] = video_id
                    video_path = task.get('video_path', '')
                    thumb_path = task.get('thumb_path', '')
                    break

            if not video_path or not os.path.exists(video_path):
                video_path = self.media_index.find(video_id)

            if not video_path or not is_video_file(video_path):
                success = False
                err_msg = 'Video file not found'
            else:
                ffmpeg_path = self.probe.resolve_ffmpeg(refresh=False)
                if not ffmpeg_path:
                    success = False
                    err_msg = self.probe.ffmpeg_error or 'ffmpeg not found'
                else:
                    success, err_msg = self._generate_video_thumbnail(
                        worker_id=worker_id,
                        ffmpeg_path=ffmpeg_path,
                        video_path=video_path,
                        thumb_path=thumb_path
                    )

            with self._condition:
                task = self._tasks.get(video_id)
                if task:
                    if success:
                        task['status'] = 'completed'
                        task['error'] = ''
                    else:
                        if self._state == 'stopped':
                            task['status'] = 'stopped'
                            task['error'] = ''
                        else:
                            task['status'] = 'failed'
                            task['error'] = err_msg
                if worker_id in self._processing:
                    del self._processing[worker_id]

                if self._state == 'running':
                    if not self._queue:
                        if not self._processing:
                            self._state = 'completed'
                            self._message = 'All thumbnail tasks completed'
                    else:
                        self._message = f'Thumbnail tasks running ({self._worker_count} workers)'
                self._touch()
                self._condition.notify_all()

    def _generate_video_thumbnail(self, worker_id: int, ffmpeg_path: str, video_path: str, thumb_path: str) -> tuple:
        """调用 ffmpeg 生成缩略图"""
        try:
            os.makedirs(os.path.dirname(thumb_path), exist_ok=True)
        except Exception as e:
            return False, f'Create thumbnail dir failed: {e}'

        command = [
            ffmpeg_path,
            '-y',
            '-hide_banner',
            '-loglevel',
            'error',
            '-ss',
            '0.5',
            '-i',
            video_path,
            '-frames:v',
            '1',
            '-vf',
            f'scale=-2:{self._max_height}',
            thumb_path
        ]

        process = None
        stderr_text = ''
        try:
            popen_kwargs = {
                'stdout': subprocess.PIPE,
                'stderr': subprocess.PIPE,
                'stdin': subprocess.DEVNULL,
                'text': True,
                'encoding': 'utf-8',
                'errors': 'ignore'
            }

            # Windows 打包场景下，避免每次调用 ffmpeg 都弹黑色控制台窗口
            if os.name == 'nt':
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = subprocess.SW_HIDE
                popen_kwargs['startupinfo'] = startupinfo

                create_no_window = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
                if create_no_window:
                    popen_kwargs['creationflags'] = create_no_window

            process = subprocess.Popen(command, **popen_kwargs)
            with self._lock:
                self._active_processes[worker_id] = process

            _, stderr_text = process.communicate(timeout=90)
            if process.returncode != 0:
                err = (stderr_text or '').strip() or f'ffmpeg exit code {process.returncode}'
                return False, err

            if not os.path.exists(thumb_path):
                return False, 'Thumbnail file not generated'
            return True, ''
        except subprocess.TimeoutExpired:
            if process:
                try:
                    process.kill()
                except Exception:
                    pass
            return False, 'ffmpeg timeout'
        except Exception as e:
            return False, str(e)
        finally:
            with self._lock:
                if self._active_processes.get(worker_id) is process:
                    self._active_processes.pop(worker_id, None)

    def _status_locked(self) -> dict:
        """在持锁状态下计算缩略图状态"""
        queued = 0
        processing_ids = list(self._processing.values())
        processing = len(processing_ids)
        completed = 0
        failed = 0
        stopped = 0

        for task in self._tasks.values():
            status = task.get('status')
            if status == 'queued':
                queued += 1
            elif status == 'completed':
                completed += 1
            elif status == 'failed':
                failed += 1
            elif status == 'stopped':
                stopped += 1

        total = len(self._tasks)
        return {
            'state': self._state,
            'message': self._message,
            'total': total,
            'queued': queued,
            'processing': processing,
            'completed': completed,
            'failed': failed,
            'stopped': stopped,
            'current_video_id': processing_ids[0] if processing_ids else '',
            'current_video_ids': processing_ids,
            'worker_count': self._worker_count,
            'ffmpeg_available': bool(self.probe.ffmpeg_path),
            'ffmpeg_path': self.probe.ffmpeg_path or '',
            'ffmpeg_error': self.probe.ffmpeg_error,
            'thumb_dir': self.thumbnail_dir or '',
            'updated_at': self._snapshot_time
        }

    def status(self) -> dict:
        """对外获取缩略图任务状态"""
        with self._lock:
            return self._status_locked()

    def start(self, force: bool = False) -> tuple:
        """开始（或重启）缩略图任务"""
        ffmpeg_path = self.probe.resolve_ffmpeg(refresh=True)
        if not ffmpeg_path:
            with self._condition:
                self._state = 'error'
                self._message = 'ffmpeg not found'
                self._touch()
            return False, 'ffmpeg not found'

        self.ensure_workers()
        stats = self._enqueue_missing(force=force)

        with self._condition:
            if self._queue or self._processing:
                self._state = 'running'
                self._message = f'Thumbnail tasks running ({self._worker_count} workers)'
            elif stats['scanned'] > 0:
                self._state = 'completed'
                self._message = 'All thumbnail tasks completed'
            else:
                self._state = 'idle'
                self._message = 'No video tasks found'
            self._touch()
            self._condition.notify_all()

        return True, f"Scanned {stats['scanned']} videos, enqueued {stats['enqueued']} tasks"

    def pause(self) -> tuple:
        """暂停缩略图任务"""
        with self._condition:
            if self._state != 'running':
                return False, 'Thumbnail tasks are not running'
            self._state = 'paused'
            self._message = 'Thumbnail tasks paused'
            self._touch()
            self._condition.notify_all()
            return True, 'Thumbnail tasks paused'

    def resume(self) -> tuple:
        """继续缩略图任务"""
        with self._condition:
            if self._state not in {'paused', 'stopped'}:
                return False, 'Thumbnail tasks are not paused'
            if not self._queue and not self._processing:
                self._state = 'completed'
                self._message = 'All thumbnail tasks completed'
                self._touch()
                self._condition.notify_all()
                return True, 'No pending thumbnail tasks'
            self._state = 'running'
            self._message = f'Thumbnail tasks running ({self._worker_count} workers)'
            self._touch()
            self._condition.notify_all()
            return True, 'Thumbnail tasks resumed'

    def stop(self) -> tuple:
        """停止缩略图任务（保留已完成结果）"""
        with self._condition:
            if self._state in {'idle'}:
                return False, 'Thumbnail tasks are not started'
            pending_ids = list(self._queue)
            self._queue = []
            for video_id in pending_ids:
                task = self._tasks.get(video_id)
                if task and task.get('status') == 'queued':
                    task['status'] = 'stopped'
            self._state = 'stopped'
            self._message = 'Thumbnail tasks stopped'
            self._touch()
            self._condition.notify_all()

        self._terminate_process()
        return True, 'Thumbnail tasks stopped'

    def delete(self, delete_files: bool = True) -> tuple:
        """删除缩略图任务（可选同时删除文件）"""
        self.stop()

        deleted_files = 0
        if delete_files and self.thumbnail_dir and os.path.exists(self.thumbnail_dir):
            try:
                for name in os.listdir(self.thumbnail_dir):
                    if not name.lower().endswith('.jpg'):
                        continue
                    file_path = os.path.join(self.thumbnail_dir, name)
                    if os.path.isfile(file_path):
                        os.remove(file_path)
                        deleted_files += 1
            except Exception as e:
                with self._condition:
                    self._state = 'error'
                    self._message = f'Delete thumbnails failed: {e}'
                    self._touch()
                    self._condition.notify_all()
                return False, str(e)

        with self._condition:
            self._tasks = {}
            self._queue = []
            self._processing = {}
            self._state = 'idle'
            self._message = 'Thumbnail tasks deleted'
            self._touch()
            self._condition.notify_all()

        if delete_files:
            return True, f'Deleted thumbnail tasks and {deleted_files} files'
        return True, 'Deleted thumbnail tasks'
