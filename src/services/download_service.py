# -*- coding: utf-8 -*-
"""媒体下载：从 media 表收集未下载的媒体，交给 aria2，并监控进度"""

import logging
import os
import re
import time

from services.media_probe import is_partial_download_path

logger = logging.getLogger(__name__)


class DownloadService:
    def __init__(self, db, deleted_db, media_index, thumbnails, probe, jobs):
        self.db = db
        self.deleted_db = deleted_db
        self.media_index = media_index
        self.thumbnails = thumbnails
        self.probe = probe
        self._jobs = jobs
        self.job = jobs.job('download')  # state: idle, downloading, completed, error, stopped
        self._tasks = []
        self._enqueued = 0
        self._enqueue_done = True
        jobs.register('download', self.status)

    def status(self) -> dict:
        with self.job.lock:
            return {
                'job_id': self.job.id,
                'state': self.job.state,
                'message': self.job.message,
                'total': self.job.total,
                'completed': self.job.completed,
                'failed': self.job.failed,
                'enqueued': self._enqueued,
                'enqueue_done': self._enqueue_done,
                'failed_items': self.failed_items(limit=20),
            }

    def collect_tasks(self, download_type: str = 'all') -> list:
        """从 media 表收集未下载媒体的下载任务（按媒体 ID 去重，最新推文在前）"""
        tasks = []
        seen = set()
        for row in self.db.iter_media(exclude_db=self.deleted_db):
            media_type = row['type']
            if download_type != 'all' and media_type != download_type:
                continue
            key = (media_type, row['media_id'])
            if key in seen:
                continue
            seen.add(key)
            if not self.media_index.is_downloaded(row['media_id'], media_type):
                tasks.append({
                    'url': row['url'],
                    'file_name': row['media_id'] + ('.jpg' if media_type == 'photo' else '.mp4'),
                    'idr': row['media_id'],
                    'file_type': media_type,
                    'record_id': row['record_id'],
                })
        return tasks

    def undownloaded_record_ids(self) -> set:
        """包含未下载媒体（含引用推文媒体）的推文 ID 集合"""
        record_ids = set()
        for row in self.db.iter_media(exclude_db=self.deleted_db):
            if row['record_id'] in record_ids:
                continue
            if not self.media_index.is_downloaded(row['media_id'], row['type']):
                record_ids.add(row['record_id'])
        return record_ids

    def _resolve_output_path(self, task_info: dict, download=None) -> str:
        """从任务信息和 aria2 返回信息中推断输出文件路径。"""
        task = task_info.get('task') or {}
        download_dir = str(task_info.get('download_dir') or '')
        file_name = str(task.get('file_name') or '')

        candidates = []
        if download_dir and file_name:
            candidates.append(os.path.normpath(os.path.join(download_dir, file_name)))

        if download:
            files = getattr(download, 'files', None) or []
            for file_info in files:
                path = str(getattr(file_info, 'path', '') or '')
                if path:
                    candidates.append(os.path.normpath(path))

        unique_candidates = []
        seen = set()
        for candidate in candidates:
            if not candidate or candidate in seen:
                continue
            seen.add(candidate)
            unique_candidates.append(candidate)

        for candidate in unique_candidates:
            if os.path.exists(candidate):
                return candidate
        return unique_candidates[0] if unique_candidates else ''

    def _cleanup_artifacts(self, file_path: str):
        """清理失败任务遗留的文件（主文件 + aria2 临时文件）。"""
        file_path = str(file_path or '').strip()
        if not file_path:
            return

        cleanup_paths = {file_path}
        if is_partial_download_path(file_path):
            cleanup_paths.add(file_path[:-6])
        else:
            cleanup_paths.add(file_path + '.aria2')
            cleanup_paths.add(file_path + '.aira2')

        for path in cleanup_paths:
            if not path:
                continue
            try:
                if os.path.isfile(path):
                    os.remove(path)
            except OSError:
                pass

    def _is_task_media_valid(self, task_info: dict, download=None) -> tuple[bool, str, str]:
        """校验 aria2 已完成任务的落地媒体是否可用。"""
        task = task_info.get('task') or {}
        file_type = str(task.get('file_type') or '').lower()
        file_name = str(task.get('file_name') or '')
        output_path = self._resolve_output_path(task_info, download)

        if not output_path:
            return False, '', 'output file missing'
        if is_partial_download_path(output_path):
            return False, output_path, 'output file is aria2 temp'
        if not os.path.isfile(output_path):
            return False, output_path, 'output file not found'

        try:
            file_size = os.path.getsize(output_path)
        except OSError:
            return False, output_path, 'output file unreadable'

        if file_size <= 0:
            return False, output_path, 'output file size is zero'

        if file_type == 'video' or file_name.lower().endswith('.mp4'):
            if os.path.splitext(output_path)[1].lower() != '.mp4':
                return False, output_path, 'output extension is not mp4'
            if not self.probe.is_playable_mp4(output_path):
                return False, output_path, 'output mp4 is not playable'

        return True, output_path, ''

    def stop(self, message: str = 'Download stopped') -> tuple[dict, int]:
        """停止下载任务，并尝试终止 aria2 进程。"""
        try:
            try:
                from aria2_manager import shutdown_global_aria2_manager
            except Exception:
                shutdown_global_aria2_manager = None

            if shutdown_global_aria2_manager:
                try:
                    shutdown_global_aria2_manager()
                except Exception:
                    pass

            with self.job.changing():
                self.job.finish('stopped', message=message)
                self._enqueue_done = True
                for task_info in self._tasks:
                    if task_info.get('status') in ('pending', 'active'):
                        task_info['status'] = 'error'
                        task_info['error_reason'] = '用户手动停止下载'
                self.job.completed = sum(1 for t in self._tasks if t.get('status') == 'complete')
                self.job.failed = sum(1 for t in self._tasks if t.get('status') == 'error')

            return {
                'success': True,
                'message': message
            }, 200
        except Exception as e:
            return {
                'success': False,
                'error': str(e)
            }, 500

    def start(
        self,
        batch_number: str = '1',
        download_type: str = 'all',
        pbs_404_retry_enabled=None
    ) -> tuple[dict, int]:
        """启动媒体下载任务，返回 (响应数据, HTTP 状态码)。"""
        try:
            from app_config import update_config
            from aria2_manager import init_global_aria2_manager

            normalized_download_type = str(download_type or 'all').lower()
            if normalized_download_type not in {'all', 'photo', 'video'}:
                normalized_download_type = 'all'
            batch_number = str(batch_number or '1').strip()
            # 批号会拼进目录名，禁止路径分隔符等字符
            if not re.fullmatch(r'[A-Za-z0-9_.-]{1,32}', batch_number) or '..' in batch_number:
                return {
                    'success': False,
                    'error': 'Invalid batch number'
                }, 400

            # 开始下载前刷新媒体缓存，避免重复下载已存在文件
            self.media_index.refresh()
            tasks = self.collect_tasks(normalized_download_type)

            if not tasks:
                return {
                    'success': True,
                    'message': 'No media to download',
                    'total': 0
                }, 200

            # 初始化 aria2
            aria2_manager = init_global_aria2_manager()
            if not aria2_manager or not aria2_manager.api:
                return {
                    'success': False,
                    'error': 'aria2c not available'
                }, 500

            # 保存批号到配置，并取得最新的基础路径
            download_updates = {'batch_number': batch_number}
            if pbs_404_retry_enabled is not None:
                download_updates['pbs_404_retry_enabled'] = bool(pbs_404_retry_enabled)
            config = update_config({'download': download_updates})
            base_path = config.get('download', 'base_path', fallback='')

            # 初始化下载状态
            with self.job.changing():
                if self.job.state == 'downloading':
                    return {
                        'success': False,
                        'error': 'Download is already running'
                    }, 409
                job_id = self.job.begin('downloading', 'Downloading...', total=len(tasks))
                self._enqueued = 0
                self._enqueue_done = False
                # 先把所有任务写入列表（pending），避免接口阻塞在逐个入队上
                self._tasks = [{
                    'gid': None,
                    'task': task,
                    'status': 'pending',  # pending, active, complete, error
                    'retry_count': 0,  # 自动恢复重试次数（仅用于 TLS 异常场景）
                    'verify_retry_count': 0,  # 文件完整性校验失败后的重试次数
                    'error_reason': '',
                } for task in tasks]

            # 后台逐个入队并监控进度
            self._jobs.submit(
                self.job, self._enqueue, aria2_manager, base_path, batch_number, job_id, name='download-enqueue'
            )
            self._jobs.submit(self.job, self._monitor, aria2_manager, job_id, name='download-monitor')

            return {
                'success': True,
                'message': f'Started downloading {len(tasks)} media files',
                'total': len(tasks)
            }, 200
        except Exception as e:
            self.job.finish('error', message=str(e))
            return {
                'success': False,
                'error': str(e)
            }, 500

    def failed_items(self, limit: int = 20) -> list[dict]:
        """收集失败任务明细，供前端展示失败原因。"""
        items = []
        safe_limit = max(1, int(limit or 20))
        for task_info in reversed(self._tasks):
            if task_info.get('status') != 'error':
                continue
            task = task_info.get('task') or {}
            reason = str(task_info.get('error_reason') or '').strip() or '未知原因'
            items.append({
                'gid': str(task_info.get('gid') or ''),
                'file_name': str(task.get('file_name') or ''),
                'url': str(task.get('url') or ''),
                'record_id': str(task.get('record_id') or ''),
                'reason': reason,
            })
            if len(items) >= safe_limit:
                break
        return items

    def _is_current(self, job_id: int) -> bool:
        """这一轮任务是否仍在进行。已被停止或取代的后台线程不能再改状态（调用方需持锁）"""
        return self.job.id == job_id and self.job.state == 'downloading'

    def _monitor(self, aria2_manager, job_id: int):
        """监控下载进度的后台线程"""
        from aria2_manager import append_aria2_failure_log, is_recoverable_tls_error

        while True:
            with self.job.lock:
                if not self._is_current(job_id):
                    break
                total = self.job.total
                tasks_snapshot = list(self._tasks)

            # 先做一次轻量统计 + 收集需要查询 aria2 的 active 任务
            to_check = []
            for task_info in tasks_snapshot:
                status = task_info.get('status')
                if status == 'active' and task_info.get('gid'):
                    to_check.append(task_info)

            updates = []
            for task_info in to_check:
                gid = task_info.get('gid')
                if not gid:
                    continue
                try:
                    download = aria2_manager.get_download(gid)
                    if download:
                        if download.status == 'complete':
                            task = task_info.get('task') or {}
                            ddir = str(task_info.get('download_dir') or '')
                            is_valid, output_path, invalid_reason = self._is_task_media_valid(task_info, download)
                            if is_valid:
                                updates.append((task_info, 'complete', ''))
                                # 增量更新媒体缓存，无需等全部完成后整库重扫即可浏览和生成缩略图
                                stem = os.path.splitext(os.path.basename(output_path))[0]
                                self.media_index.add(stem, output_path)
                                if task.get('file_type') == 'video':
                                    self.thumbnails.maybe_enqueue(stem)
                            else:
                                verify_retry_count = int(task_info.get('verify_retry_count') or 0)
                                append_aria2_failure_log(
                                    source='web_monitor',
                                    kind='invalid_completed_file',
                                    gid=str(gid),
                                    url=str(task.get('url', '') or ''),
                                    download_dir=ddir,
                                    file_name=str(task.get('file_name', '') or ''),
                                    record_id=str(task.get('record_id', '') or ''),
                                    detail=f"{invalid_reason}; path={output_path or 'N/A'}",
                                )
                                self._cleanup_artifacts(output_path)

                                if verify_retry_count < 1:
                                    retry_download = aria2_manager.add_download(
                                        task.get('url', ''),
                                        ddir,
                                        task.get('file_name', ''),
                                        record_id=str(task.get('record_id', '') or ''),
                                    )
                                    if retry_download:
                                        task_info['gid'] = retry_download.gid
                                        task_info['status'] = 'active'
                                        task_info['verify_retry_count'] = verify_retry_count + 1
                                        task_info['error_reason'] = ''
                                        continue
                                updates.append((task_info, 'error', f'文件校验失败：{invalid_reason}'))
                        elif download.status in ('error', 'removed'):
                            task = task_info.get('task') or {}
                            ddir = str(task_info.get('download_dir') or '')
                            err_line = getattr(download, 'error_message', None) or ''
                            retry_count = int(task_info.get('retry_count') or 0)

                            # 长时间运行后，aria2 偶发出现 TLS 握手异常：自动重启并重试一次当前任务。
                            if (
                                download.status == 'error'
                                and retry_count < 1
                                and is_recoverable_tls_error(err_line)
                                and aria2_manager.recover_from_tls_error(err_line)
                            ):
                                retry_download = aria2_manager.add_download(
                                    task.get('url', ''),
                                    ddir,
                                    task.get('file_name', ''),
                                    record_id=str(task.get('record_id', '') or ''),
                                )
                                if retry_download:
                                    task_info['gid'] = retry_download.gid
                                    task_info['status'] = 'active'
                                    task_info['retry_count'] = retry_count + 1
                                    task_info['error_reason'] = ''
                                    continue

                            kind = 'aria2_removed' if download.status == 'removed' else 'aria2_error'
                            if download.status == 'removed' and not err_line:
                                err_line = 'aria2 任务状态为 removed（可能被取消或会话结束）'
                            log_kw = dict(
                                source='web_monitor',
                                kind=kind,
                                gid=str(gid),
                                url=str(task.get('url', '') or ''),
                                download_dir=ddir,
                                file_name=str(task.get('file_name', '') or ''),
                                record_id=str(task.get('record_id', '') or ''),
                                detail=err_line,
                            )
                            if download.status == 'error':
                                log_kw['extra_formatter'] = (
                                    lambda d=download: f'completed={getattr(d, "completed_length", 0)} total={getattr(d, "total_length", 0)}'
                                )
                            append_aria2_failure_log(**log_kw)
                            updates.append((task_info, 'error', err_line or '下载失败（未知 aria2 错误）'))
                    else:
                        updates.append((task_info, 'error', '无法从 aria2 获取任务状态'))
                except Exception:
                    # 查询失败时不改变状态，避免误判
                    pass

            if updates:
                with self.job.changing():
                    for task_info, new_status, error_reason in updates:
                        # 只更新仍处于 active 的任务，避免并发覆盖
                        if task_info.get('status') == 'active':
                            task_info['status'] = new_status
                            task_info['error_reason'] = error_reason or ''

            with self.job.changing():
                if not self._is_current(job_id):
                    break
                # 重新统计（以 self._tasks 为准）
                completed = sum(1 for t in self._tasks if t.get('status') == 'complete')
                failed = sum(1 for t in self._tasks if t.get('status') == 'error')
                self.job.completed = completed
                self.job.failed = failed

                # 全部任务都入队完成后，才允许进入 completed
                finished = self._enqueue_done and (completed + failed) >= total

            if finished:
                # 重新扫描目录耗时较长，放在锁外；状态最后才置为 completed，前端看到完成时索引已是最新
                self.media_index.refresh()
                with self.job.changing():
                    if self._is_current(job_id):
                        self.job.finish('completed', message=f'Completed: {completed}, Failed: {failed}')
                break

            time.sleep(0.5)

    def _enqueue(self, aria2_manager, base_path: str, batch_number: str, job_id: int):
        """将下载任务逐个加入 aria2 队列（后台线程）。"""
        try:
            from app_config import get_download_path

            with self.job.lock:
                tasks_snapshot = list(self._tasks)

            for task_info in tasks_snapshot:
                with self.job.lock:
                    if not self._is_current(job_id):
                        break
                    # 已经处理过的不再重复入队
                    if task_info.get('status') != 'pending':
                        continue
                    task = task_info.get('task') or {}

                download_dir = get_download_path(base_path, task.get('file_type'), batch_number)
                os.makedirs(download_dir, exist_ok=True)

                download = aria2_manager.add_download(
                    task.get('url', ''),
                    download_dir,
                    task.get('file_name', ''),
                    record_id=str(task.get('record_id', '') or ''),
                )

                with self.job.changing():
                    if not self._is_current(job_id):
                        break
                    if download:
                        task_info['gid'] = download.gid
                        task_info['status'] = 'active'
                        task_info['download_dir'] = download_dir
                        task_info['error_reason'] = ''
                    else:
                        task_info['status'] = 'error'
                        task_info['download_dir'] = download_dir
                        task_info['error_reason'] = 'aria2 入队失败（未创建下载任务）'
                    self._enqueued += 1
        except Exception as e:
            self.job.finish('error', message=str(e))
        finally:
            with self.job.changing():
                if self.job.id == job_id:
                    self._enqueue_done = True
