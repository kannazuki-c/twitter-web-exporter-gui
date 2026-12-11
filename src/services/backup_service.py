# -*- coding: utf-8 -*-
"""Web 端发起的备份同步"""

import logging

logger = logging.getLogger(__name__)


class BackupService:
    def __init__(self, jobs):
        self._jobs = jobs
        self.job = jobs.job('backup')  # state: idle, syncing, completed, error, stopped
        self._manager = None
        self._reset_current()
        jobs.register('backup', self.status)

    def _reset_current(self):
        self._current_dest = ''
        self._current_file = ''
        self._current_total_files = 0
        self._current_completed_files = 0
        self._current_percentage = 0
        self._current_status = ''

    def check(self) -> dict:
        """检查各个目的地的同步状态"""
        from src.utils.BackupManager import BackupManager

        manager = BackupManager()
        results = manager.check_all_status()
        needs_sync, total = manager.get_sync_summary(results)
        return {
            'success': True,
            'results': [{
                'path': result.destination.path,
                'accessible': result.accessible,
                'needs_sync': result.needs_sync,
                'error': result.error,
                'missing_files': result.missing_files,
                'hash_mismatch': result.hash_mismatch,
                'databases_need_sync': result.databases_need_sync,
                'downloads_need_sync': result.downloads_need_sync,
                'profile_images_need_sync': result.profile_images_need_sync,
                'restore_points_need_sync': result.restore_points_need_sync,
                'config_need_sync': result.config_need_sync,
            } for result in results],
            'needs_sync_count': needs_sync,
            'total_count': total
        }

    def start(self) -> dict:
        """启动同步；没有需要同步的目的地时直接完成"""
        from src.utils.BackupManager import BackupManager

        with self.job.changing():
            if self.job.state == 'syncing':
                return {'success': False, 'error': 'Backup sync is already running'}
            job_id = self.job.begin('syncing')
            self._reset_current()

        try:
            manager = BackupManager()
            self._manager = manager
            results = manager.check_all_status()
        except Exception as exc:
            self.job.finish('error', message=str(exc))
            raise

        needs_sync = [r for r in results if r.needs_sync and r.accessible]
        if not needs_sync:
            self.job.finish('completed')
            return {'success': True, 'message': 'Nothing to sync', 'total': 0}

        self.job.update(total=len(needs_sync))
        self._jobs.submit(self.job, self._run, job_id, manager, needs_sync, name='backup-sync')
        return {
            'success': True,
            'message': f'Started syncing {len(needs_sync)} destinations',
            'total': len(needs_sync)
        }

    def _run(self, job_id: int, manager, needs_sync: list):
        def on_progress(progress):
            with self.job.changing():
                self._current_file = progress.current_file
                self.job.message = f'{progress.percentage}%'
                self._current_total_files = getattr(progress, 'total_files', 0) or 0
                self._current_completed_files = getattr(progress, 'completed_files', 0) or 0
                self._current_percentage = getattr(progress, 'percentage', 0) or 0
                self._current_status = getattr(progress, 'status', '') or ''

        def superseded() -> bool:
            # 取消后立刻重新开始时 cancel 标记已被清除，还要靠 id 判断这一轮是否已被取代
            return self.job.cancelled or self.job.id != job_id

        for index, result in enumerate(needs_sync):
            if superseded():
                return

            with self.job.changing():
                self._current_dest = result.destination.path
                self.job.completed = index
                self._current_total_files = 0
                self._current_completed_files = 0
                self._current_percentage = 0
                self._current_status = 'syncing'

            success, message = manager.sync_destination(result.destination, on_progress)
            if superseded():
                return
            if not success:
                self.job.finish('error', message=f'{result.destination.path}: {message}')
                return

            self.job.update(completed=index + 1)

        self.job.finish('completed', message='Sync completed')

    def cancel(self):
        """取消同步：在下一个检查点停止（正在运行的单个 robocopy 会先跑完）"""
        self.job.request_cancel()
        self.job.finish('stopped', message='Sync cancelled')
        if self._manager:
            self._manager.cancel_sync()

    def status(self) -> dict:
        with self.job.lock:
            state = self.job.state
            total = self.job.total
            completed = self.job.completed
            current_percentage = self._current_percentage or 0

            overall_percentage = 0.0
            if state == 'completed':
                overall_percentage = 100.0
            elif total > 0:
                overall_percentage = (completed + current_percentage / 100.0) / total * 100.0
                overall_percentage = min(100.0, max(0.0, overall_percentage))

            return {
                'state': state,
                'message': self.job.message,
                'total': total,
                'completed': completed,
                'current_dest': self._current_dest,
                'current_file': self._current_file,
                'current_total_files': self._current_total_files,
                'current_completed_files': self._current_completed_files,
                'current_percentage': current_percentage,
                'current_status': self._current_status,
                'overall_percentage': overall_percentage,
                'finished_at': self.job.finished_at,
            }

    def last_sync_at(self) -> float:
        """最近一次成功同步的时间（秒级时间戳），仪表盘用"""
        from src.utils.BackupManager import read_last_sync_at

        return read_last_sync_at()
