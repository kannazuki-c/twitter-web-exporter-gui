# -*- coding: utf-8 -*-
# @Author: 神无月可乐
# @Create at: 2025/12/23
"""备份设置对话框模块

提供备份设置的 GUI 界面，包括目的地管理、同步配置和同步执行。
"""
import os
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QListWidget, QListWidgetItem, QGroupBox, QCheckBox, QComboBox,
    QFileDialog, QMessageBox, QProgressBar, QFrame, QWidget,
    QLineEdit, QFormLayout, QDialogButtonBox
)

from i18n import t
from src.utils.BackupManager import BackupManager, BackupDestination, SyncCheckResult, SyncProgress
from src.utils.BackupThread import BackupCheckThread, BackupSyncThread


class DestinationEditDialog(QDialog):
    """目的地编辑对话框"""
    
    def __init__(self, destination: BackupDestination = None, parent=None):
        super().__init__(parent)
        self.destination = destination or BackupDestination(path="")
        self.setWindowTitle(t('backup_edit_destination'))
        self.setMinimumWidth(500)
        self.setup_ui()
        self.load_values()
    
    def setup_ui(self):
        layout = QVBoxLayout(self)
        
        # 路径输入
        path_layout = QHBoxLayout()
        path_label = QLabel(t('backup_dest_path'))
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText(t('backup_path_placeholder'))
        self.browse_btn = QPushButton(t('browse'))
        self.browse_btn.clicked.connect(self.browse_path)
        path_layout.addWidget(path_label)
        path_layout.addWidget(self.path_edit, 1)
        path_layout.addWidget(self.browse_btn)
        layout.addLayout(path_layout)
        
        # 备份内容组
        content_group = QGroupBox(t('backup_content'))
        content_layout = QVBoxLayout()
        
        # 数据库
        self.db_checkbox = QCheckBox(t('backup_databases'))
        content_layout.addWidget(self.db_checkbox)
        
        # 配置文件
        self.config_checkbox = QCheckBox(t('backup_config'))
        content_layout.addWidget(self.config_checkbox)
        
        # 下载文件目录
        downloads_layout = QHBoxLayout()
        self.downloads_checkbox = QCheckBox(t('backup_downloads'))
        self.downloads_mode = QComboBox()
        self.downloads_mode.addItem(t('backup_mode_incremental'), "incremental")
        self.downloads_mode.addItem(t('backup_mode_mirror'), "mirror")
        downloads_layout.addWidget(self.downloads_checkbox)
        downloads_layout.addStretch()
        downloads_layout.addWidget(QLabel(t('backup_sync_mode')))
        downloads_layout.addWidget(self.downloads_mode)
        content_layout.addLayout(downloads_layout)
        
        # 头像缓存目录
        profile_layout = QHBoxLayout()
        self.profile_checkbox = QCheckBox(t('backup_profile_images'))
        self.profile_mode = QComboBox()
        self.profile_mode.addItem(t('backup_mode_incremental'), "incremental")
        self.profile_mode.addItem(t('backup_mode_mirror'), "mirror")
        profile_layout.addWidget(self.profile_checkbox)
        profile_layout.addStretch()
        profile_layout.addWidget(QLabel(t('backup_sync_mode')))
        profile_layout.addWidget(self.profile_mode)
        content_layout.addLayout(profile_layout)
        
        # 还原点目录
        restore_layout = QHBoxLayout()
        self.restore_checkbox = QCheckBox(t('backup_restore_points'))
        self.restore_mode = QComboBox()
        self.restore_mode.addItem(t('backup_mode_incremental'), "incremental")
        self.restore_mode.addItem(t('backup_mode_mirror'), "mirror")
        restore_layout.addWidget(self.restore_checkbox)
        restore_layout.addStretch()
        restore_layout.addWidget(QLabel(t('backup_sync_mode')))
        restore_layout.addWidget(self.restore_mode)
        content_layout.addLayout(restore_layout)
        
        content_group.setLayout(content_layout)
        layout.addWidget(content_group)
        
        # 按钮
        button_box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        button_box.accepted.connect(self.accept)
        button_box.rejected.connect(self.reject)
        layout.addWidget(button_box)
    
    def browse_path(self):
        """浏览选择目录"""
        path = QFileDialog.getExistingDirectory(
            self,
            t('backup_select_destination'),
            self.path_edit.text() or os.path.expanduser("~")
        )
        if path:
            self.path_edit.setText(path)
    
    def load_values(self):
        """加载现有值到控件"""
        self.path_edit.setText(self.destination.path)
        self.db_checkbox.setChecked(self.destination.sync_databases)
        self.config_checkbox.setChecked(self.destination.sync_config)
        self.downloads_checkbox.setChecked(self.destination.sync_downloads)
        self.profile_checkbox.setChecked(self.destination.sync_profile_images)
        self.restore_checkbox.setChecked(self.destination.sync_restore_points)
        
        # 设置模式
        idx = self.downloads_mode.findData(self.destination.downloads_mode)
        if idx >= 0:
            self.downloads_mode.setCurrentIndex(idx)
        idx = self.profile_mode.findData(self.destination.profile_images_mode)
        if idx >= 0:
            self.profile_mode.setCurrentIndex(idx)
        idx = self.restore_mode.findData(self.destination.restore_points_mode)
        if idx >= 0:
            self.restore_mode.setCurrentIndex(idx)
    
    def get_destination(self) -> BackupDestination:
        """获取编辑后的目的地配置"""
        return BackupDestination(
            path=self.path_edit.text().strip(),
            sync_databases=self.db_checkbox.isChecked(),
            sync_config=self.config_checkbox.isChecked(),
            sync_downloads=self.downloads_checkbox.isChecked(),
            sync_profile_images=self.profile_checkbox.isChecked(),
            sync_restore_points=self.restore_checkbox.isChecked(),
            downloads_mode=self.downloads_mode.currentData(),
            profile_images_mode=self.profile_mode.currentData(),
            restore_points_mode=self.restore_mode.currentData(),
            enabled=self.destination.enabled,
        )
    
    def accept(self):
        """验证并接受"""
        path = self.path_edit.text().strip()
        if not path:
            QMessageBox.warning(self, t('error'), t('backup_path_required'))
            return
        super().accept()


class BackupSettingsDialog(QDialog):
    """备份设置对话框"""
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(t('backup_settings_title'))
        self.resize(600, 500)
        
        self.backup_manager = BackupManager()
        self._check_thread = None
        self._sync_thread = None
        self._check_results: list[SyncCheckResult] = []
        
        self.setup_ui()
        self.refresh_destination_list()
        
        # 延迟检查状态
        QTimer.singleShot(500, self.check_status)
    
    def setup_ui(self):
        layout = QVBoxLayout(self)
        
        # 目的地列表区域
        dest_group = QGroupBox(t('backup_destinations'))
        dest_layout = QVBoxLayout()
        
        # 按钮栏
        btn_layout = QHBoxLayout()
        self.add_btn = QPushButton(t('backup_add'))
        self.add_btn.clicked.connect(self.add_destination)
        self.edit_btn = QPushButton(t('backup_edit'))
        self.edit_btn.clicked.connect(self.edit_destination)
        self.remove_btn = QPushButton(t('backup_remove'))
        self.remove_btn.clicked.connect(self.remove_destination)
        btn_layout.addWidget(self.add_btn)
        btn_layout.addWidget(self.edit_btn)
        btn_layout.addWidget(self.remove_btn)
        btn_layout.addStretch()
        dest_layout.addLayout(btn_layout)
        
        # 目的地列表
        self.dest_list = QListWidget()
        self.dest_list.setMinimumHeight(150)
        self.dest_list.itemSelectionChanged.connect(self.on_selection_changed)
        self.dest_list.itemDoubleClicked.connect(self.edit_destination)
        dest_layout.addWidget(self.dest_list)
        
        dest_group.setLayout(dest_layout)
        layout.addWidget(dest_group)
        
        # 选中目的地的配置预览
        self.preview_group = QGroupBox(t('backup_selected_config'))
        preview_layout = QVBoxLayout()
        self.preview_label = QLabel(t('backup_select_to_view'))
        self.preview_label.setWordWrap(True)
        preview_layout.addWidget(self.preview_label)
        self.preview_group.setLayout(preview_layout)
        layout.addWidget(self.preview_group)
        
        # 分隔线
        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setFrameShadow(QFrame.Sunken)
        layout.addWidget(line)
        
        # 底部状态栏和按钮
        bottom_layout = QHBoxLayout()
        
        # 状态指示
        self.status_indicator = QLabel("●")
        self.status_indicator.setFixedWidth(20)
        self.status_indicator.setStyleSheet("color: #666666; font-size: 16px;")
        bottom_layout.addWidget(self.status_indicator)
        
        self.status_label = QLabel(t('backup_checking'))
        bottom_layout.addWidget(self.status_label)
        
        bottom_layout.addStretch()
        
        # 刷新按钮
        self.refresh_btn = QPushButton(t('backup_refresh'))
        self.refresh_btn.clicked.connect(self.check_status)
        bottom_layout.addWidget(self.refresh_btn)
        
        # 立即同步按钮
        self.sync_btn = QPushButton(t('backup_sync_now'))
        self.sync_btn.clicked.connect(self.start_sync)
        bottom_layout.addWidget(self.sync_btn)
        
        layout.addLayout(bottom_layout)
        
        # 进度条（默认隐藏）
        self.progress_frame = QFrame()
        progress_layout = QVBoxLayout()
        progress_layout.setContentsMargins(0, 0, 0, 0)
        
        self.progress_label = QLabel("")
        progress_layout.addWidget(self.progress_label)
        
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        progress_layout.addWidget(self.progress_bar)
        
        self.cancel_btn = QPushButton(t('cancel'))
        self.cancel_btn.clicked.connect(self.cancel_sync)
        progress_layout.addWidget(self.cancel_btn, alignment=Qt.AlignRight)
        
        self.progress_frame.setLayout(progress_layout)
        self.progress_frame.setVisible(False)
        layout.addWidget(self.progress_frame)
        
        # 初始按钮状态
        self.edit_btn.setEnabled(False)
        self.remove_btn.setEnabled(False)
    
    def refresh_destination_list(self):
        """刷新目的地列表"""
        self.dest_list.clear()
        for dest in self.backup_manager.destinations:
            item = QListWidgetItem()
            # 找到对应的检查结果
            result = next((r for r in self._check_results if r.destination.path == dest.path), None)
            
            if result:
                if not result.accessible:
                    icon = "❌"
                    status = t('backup_inaccessible')
                elif result.needs_sync:
                    icon = "⚠"
                    status = t('backup_needs_sync')
                else:
                    icon = "✓"
                    status = t('backup_synced')
            else:
                icon = "○"
                status = ""
            
            text = f"{icon} {dest.path}"
            if status:
                text += f"  [{status}]"
            item.setText(text)
            item.setData(Qt.UserRole, dest)
            self.dest_list.addItem(item)
    
    def on_selection_changed(self):
        """列表选择改变"""
        has_selection = len(self.dest_list.selectedItems()) > 0
        self.edit_btn.setEnabled(has_selection)
        self.remove_btn.setEnabled(has_selection)
        
        if has_selection:
            item = self.dest_list.currentItem()
            dest: BackupDestination = item.data(Qt.UserRole)
            self.update_preview(dest)
        else:
            self.preview_label.setText(t('backup_select_to_view'))
    
    def update_preview(self, dest: BackupDestination):
        """更新配置预览"""
        items = []
        if dest.sync_databases:
            items.append(f"• {t('backup_databases')}")
        if dest.sync_config:
            items.append(f"• {t('backup_config')}")
        if dest.sync_downloads:
            mode = t('backup_mode_incremental') if dest.downloads_mode == "incremental" else t('backup_mode_mirror')
            items.append(f"• {t('backup_downloads')} ({mode})")
        if dest.sync_profile_images:
            mode = t('backup_mode_incremental') if dest.profile_images_mode == "incremental" else t('backup_mode_mirror')
            items.append(f"• {t('backup_profile_images')} ({mode})")
        if dest.sync_restore_points:
            mode = t('backup_mode_incremental') if dest.restore_points_mode == "incremental" else t('backup_mode_mirror')
            items.append(f"• {t('backup_restore_points')} ({mode})")
        
        if items:
            self.preview_label.setText("\n".join(items))
        else:
            self.preview_label.setText(t('backup_no_content_selected'))
    
    def add_destination(self):
        """添加目的地"""
        dialog = DestinationEditDialog(parent=self)
        if dialog.exec() == QDialog.Accepted:
            dest = dialog.get_destination()
            self.backup_manager.add_destination(dest)
            self.refresh_destination_list()
            self.check_status()
    
    def edit_destination(self):
        """编辑目的地"""
        items = self.dest_list.selectedItems()
        if not items:
            return
        
        item = items[0]
        dest: BackupDestination = item.data(Qt.UserRole)
        index = self.dest_list.row(item)
        
        dialog = DestinationEditDialog(dest, parent=self)
        if dialog.exec() == QDialog.Accepted:
            new_dest = dialog.get_destination()
            self.backup_manager.update_destination(index, new_dest)
            self.refresh_destination_list()
            self.check_status()
    
    def remove_destination(self):
        """移除目的地"""
        items = self.dest_list.selectedItems()
        if not items:
            return
        
        item = items[0]
        dest: BackupDestination = item.data(Qt.UserRole)
        
        reply = QMessageBox.question(
            self,
            t('backup_remove_confirm_title'),
            t('backup_remove_confirm_msg', path=dest.path),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        
        if reply == QMessageBox.Yes:
            index = self.dest_list.row(item)
            self.backup_manager.remove_destination(index)
            self.refresh_destination_list()
            self.check_status()
    
    def check_status(self):
        """检查同步状态"""
        if self._check_thread and self._check_thread.isRunning():
            return
        
        self.status_indicator.setStyleSheet("color: #666666; font-size: 16px;")
        self.status_label.setText(t('backup_checking'))
        self.refresh_btn.setEnabled(False)
        self.sync_btn.setEnabled(False)
        
        self._check_results = []
        self._check_thread = BackupCheckThread(self.backup_manager, self)
        self._check_thread.all_checked.connect(self._on_check_completed)
        self._check_thread.error.connect(self._on_check_error)
        self._check_thread.start()
    
    def _on_check_completed(self, results: list):
        """检查完成回调"""
        self._check_results = results
        self.refresh_btn.setEnabled(True)
        self.sync_btn.setEnabled(True)
        
        needs_sync, total = self.backup_manager.get_sync_summary(results)
        
        if total == 0:
            self.status_indicator.setStyleSheet("color: #666666; font-size: 16px;")
            self.status_label.setText(t('backup_no_destinations'))
            self.sync_btn.setEnabled(False)
        elif needs_sync > 0:
            self.status_indicator.setStyleSheet("color: #EAB308; font-size: 16px;")
            self.status_label.setText(t('backup_status_needs_sync', count=needs_sync))
        else:
            self.status_indicator.setStyleSheet("color: #22C55E; font-size: 16px;")
            self.status_label.setText(t('backup_status_synced'))
        
        self.refresh_destination_list()
    
    def _on_check_error(self, error: str):
        """检查出错回调"""
        self.refresh_btn.setEnabled(True)
        self.sync_btn.setEnabled(True)
        self.status_indicator.setStyleSheet("color: #EF4444; font-size: 16px;")
        self.status_label.setText(t('backup_check_error', error=error))
    
    def start_sync(self):
        """开始同步"""
        if self._sync_thread and self._sync_thread.isRunning():
            return
        
        # 检查是否有需要同步的目的地
        needs_sync = [r for r in self._check_results if r.needs_sync and r.accessible]
        if not needs_sync:
            QMessageBox.information(self, t('hint'), t('backup_nothing_to_sync'))
            return
        
        # 显示进度条
        self.progress_frame.setVisible(True)
        self.progress_bar.setValue(0)
        self.progress_label.setText(t('backup_syncing'))
        
        # 禁用其他控件
        self.add_btn.setEnabled(False)
        self.edit_btn.setEnabled(False)
        self.remove_btn.setEnabled(False)
        self.refresh_btn.setEnabled(False)
        self.sync_btn.setEnabled(False)
        self.dest_list.setEnabled(False)
        
        # 只同步需要同步的目的地
        destinations = [r.destination for r in needs_sync]
        
        self._sync_thread = BackupSyncThread(self.backup_manager, destinations, self)
        self._sync_thread.progress.connect(self._on_sync_progress)
        self._sync_thread.destination_completed.connect(self._on_destination_completed)
        self._sync_thread.all_completed.connect(self._on_sync_completed)
        self._sync_thread.error.connect(self._on_sync_error)
        self._sync_thread.start()
    
    def cancel_sync(self):
        """取消同步"""
        if self._sync_thread and self._sync_thread.isRunning():
            self._sync_thread.cancel()
            self.cancel_btn.setEnabled(False)
            self.progress_label.setText(t('backup_cancelling'))
    
    def _on_sync_progress(self, progress: SyncProgress):
        """同步进度回调"""
        self.progress_bar.setValue(progress.percentage)
        self.progress_label.setText(
            t('backup_syncing_file', dest=progress.destination_path, file=progress.current_file)
        )
    
    def _on_destination_completed(self, dest: BackupDestination, success: bool, msg: str):
        """单个目的地同步完成"""
        pass  # 可以在这里更新列表项状态
    
    def _on_sync_completed(self, results: list):
        """同步完成回调"""
        self.progress_frame.setVisible(False)
        
        # 恢复控件状态
        self.add_btn.setEnabled(True)
        self.refresh_btn.setEnabled(True)
        self.sync_btn.setEnabled(True)
        self.dest_list.setEnabled(True)
        self.cancel_btn.setEnabled(True)
        self.on_selection_changed()  # 恢复编辑/删除按钮状态
        
        # 统计结果
        success_count = sum(1 for _, success, _ in results if success)
        failed_count = len(results) - success_count
        
        if failed_count == 0:
            QMessageBox.information(
                self,
                t('backup_complete'),
                t('backup_complete_msg', count=success_count)
            )
        else:
            failed_msgs = [f"{dest.path}: {msg}" for dest, success, msg in results if not success]
            QMessageBox.warning(
                self,
                t('backup_complete_with_errors'),
                t('backup_complete_with_errors_msg', success=success_count, failed=failed_count) +
                "\n\n" + "\n".join(failed_msgs)
            )
        
        # 重新检查状态
        self.check_status()
    
    def _on_sync_error(self, error: str):
        """同步出错回调"""
        self.progress_frame.setVisible(False)
        
        # 恢复控件状态
        self.add_btn.setEnabled(True)
        self.refresh_btn.setEnabled(True)
        self.sync_btn.setEnabled(True)
        self.dest_list.setEnabled(True)
        self.cancel_btn.setEnabled(True)
        self.on_selection_changed()
        
        QMessageBox.critical(self, t('error'), t('backup_sync_error', error=error))
    
    def closeEvent(self, event):
        """关闭事件"""
        # 停止检查线程
        if self._check_thread and self._check_thread.isRunning():
            self._check_thread.cancel()
            self._check_thread.wait(1000)
        
        # 停止同步线程
        if self._sync_thread and self._sync_thread.isRunning():
            reply = QMessageBox.question(
                self,
                t('backup_close_confirm_title'),
                t('backup_close_confirm_msg'),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No
            )
            if reply == QMessageBox.No:
                event.ignore()
                return
            self._sync_thread.cancel()
            self._sync_thread.wait(2000)
        
        event.accept()

