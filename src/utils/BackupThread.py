# -*- coding: utf-8 -*-
# @Author: 神无月可乐
# @Create at: 2025/12/23
"""备份同步线程模块

提供用于检查同步状态和执行同步的 QThread 类。
"""
from PySide6.QtCore import QThread, Signal

from src.utils.BackupManager import BackupManager, SyncCheckResult, SyncProgress, BackupDestination


class BackupCheckThread(QThread):
    """检查同步状态的线程"""
    
    # 单个目的地检查完成
    destination_checked = Signal(SyncCheckResult)
    # 全部检查完成
    all_checked = Signal(list)  # list[SyncCheckResult]
    # 检查出错
    error = Signal(str)
    
    def __init__(self, backup_manager: BackupManager, parent=None):
        super().__init__(parent)
        self.backup_manager = backup_manager
        self._cancelled = False
    
    def cancel(self):
        """取消检查"""
        self._cancelled = True
    
    def run(self):
        try:
            results = []
            for dest in self.backup_manager.destinations:
                if self._cancelled:
                    break
                if dest.enabled:
                    result = self.backup_manager.check_destination_status(dest)
                    results.append(result)
                    self.destination_checked.emit(result)
            
            if not self._cancelled:
                self.all_checked.emit(results)
        except Exception as e:
            self.error.emit(str(e))


class BackupSyncThread(QThread):
    """执行同步的线程"""
    
    # 同步进度更新
    progress = Signal(SyncProgress)
    # 单个目的地同步完成
    destination_completed = Signal(BackupDestination, bool, str)  # (目的地, 成功, 消息)
    # 全部同步完成
    all_completed = Signal(list)  # list[(BackupDestination, bool, str)]
    # 同步出错
    error = Signal(str)
    
    def __init__(self, backup_manager: BackupManager, destinations: list[BackupDestination] = None, parent=None):
        """
        Args:
            backup_manager: 备份管理器
            destinations: 要同步的目的地列表，为 None 时同步所有启用的目的地
        """
        super().__init__(parent)
        self.backup_manager = backup_manager
        self.destinations = destinations
        self._cancelled = False
    
    def cancel(self):
        """取消同步"""
        self._cancelled = True
        self.backup_manager.cancel_sync()
    
    def run(self):
        try:
            results = []
            destinations = self.destinations or [d for d in self.backup_manager.destinations if d.enabled]
            
            for dest in destinations:
                if self._cancelled:
                    results.append((dest, False, "已取消"))
                    break
                
                success, msg = self.backup_manager.sync_destination(
                    dest,
                    progress_callback=self._on_progress
                )
                results.append((dest, success, msg))
                self.destination_completed.emit(dest, success, msg)
            
            self.all_completed.emit(results)
        except Exception as e:
            self.error.emit(str(e))
    
    def _on_progress(self, progress: SyncProgress):
        """进度回调"""
        self.progress.emit(progress)

