# -*- coding: utf-8 -*-
"""开机自动运行后台服务的设置窗口"""
import os

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout

from boot_task import (
	is_task_for_this_directory, is_tray_autostart_enabled, launch_script, query_boot_task, set_tray_autostart
)
from i18n import t
from log_setup import get_log_dir

# 注册在提权窗口里进行，这段时间内定时刷新状态
_WATCH_INTERVAL_MS = 2000
_WATCH_ROUNDS = 60


class BootTaskDialog(QDialog):
	def __init__(self, parent=None):
		super().__init__(parent)
		self.setWindowTitle(t('boot_task_title'))
		self.resize(520, 300)

		self.status_label = QLabel()
		self.status_label.setWordWrap(True)

		note = QLabel(t('boot_task_note'))
		note.setWordWrap(True)
		note.setStyleSheet("color: gray;")

		self.tray_checkbox = QCheckBox(t('boot_task_tray_autostart'))
		self.tray_checkbox.setChecked(is_tray_autostart_enabled())
		self.tray_checkbox.toggled.connect(self.on_tray_autostart_toggled)

		self.install_btn = QPushButton(t('boot_task_install'))
		self.install_btn.clicked.connect(lambda: self.run_script('Install'))
		self.uninstall_btn = QPushButton(t('boot_task_uninstall'))
		self.uninstall_btn.clicked.connect(lambda: self.run_script('Uninstall'))
		logs_btn = QPushButton(t('boot_task_open_logs'))
		logs_btn.clicked.connect(self.open_logs)

		buttons = QHBoxLayout()
		buttons.addWidget(self.install_btn)
		buttons.addWidget(self.uninstall_btn)
		buttons.addStretch()
		buttons.addWidget(logs_btn)

		layout = QVBoxLayout(self)
		layout.addWidget(self.status_label)
		layout.addWidget(note)
		layout.addWidget(self.tray_checkbox)
		layout.addStretch()
		layout.addLayout(buttons)

		self._watch_left = 0
		self._watch_timer = QTimer(self)
		self._watch_timer.setInterval(_WATCH_INTERVAL_MS)
		self._watch_timer.timeout.connect(self._on_watch_tick)

		self.refresh()

	def on_tray_autostart_toggled(self, checked: bool):
		try:
			set_tray_autostart(checked)
		except OSError as e:
			QMessageBox.warning(self, t('error'), str(e))

	def refresh(self):
		task = query_boot_task()
		if not task:
			text, color = t('boot_task_none'), 'gray'
		elif is_task_for_this_directory(task):
			text, color = t('boot_task_installed', user=task.get('user', '')), '#22C55E'
		else:
			text, color = t('boot_task_other_dir', path=task.get('working_dir', '')), '#EAB308'
		self.status_label.setText(text)
		self.status_label.setStyleSheet(f"color: {color};")
		self.install_btn.setText(t('boot_task_reinstall') if task else t('boot_task_install'))
		self.uninstall_btn.setEnabled(bool(task))

	def run_script(self, action: str):
		if not launch_script(action):
			QMessageBox.warning(self, t('error'), t('boot_task_launch_failed'))
			return
		self._watch_left = _WATCH_ROUNDS
		self._watch_timer.start()

	def _on_watch_tick(self):
		self.refresh()
		self._watch_left -= 1
		if self._watch_left <= 0:
			self._watch_timer.stop()

	def open_logs(self):
		QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.abspath(get_log_dir())))
