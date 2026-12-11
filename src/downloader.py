"""桌面端的下载窗口。配置在 app_config，aria2 进程管理在 aria2_manager，这两个模块不依赖 Qt"""
import os
import threading
import time
import logging
from PySide6.QtWidgets import (
	QApplication, QVBoxLayout,
	QPushButton, QProgressBar, QLabel, QTableWidget, QTableWidgetItem, QDialog, QHBoxLayout, QLineEdit,
	QSpinBox, QCheckBox, QMessageBox
)
from PySide6.QtCore import Signal, QObject, QTimer
from PySide6.QtGui import QScreen
from app_config import get_download_path, load_config, update_config
from aria2_manager import append_aria2_failure_log, apply_global_options, init_global_aria2_manager, is_recoverable_tls_error
from i18n import t
from service_client import ServiceClient

logger = logging.getLogger(__name__)


class DownloadMonitor(QObject):
	"""监控 aria2 下载进度"""
	progress = Signal(int, int)  # 任务ID, 进度百分比
	status_update = Signal(int, str)  # 任务ID, 状态
	finished = Signal(int)  # 任务ID

	def __init__(self, task_id, gid, aria2_manager, task_meta=None, parent=None):
		super().__init__(parent)
		self.task_id = task_id
		self.gid = gid
		self.aria2_manager = aria2_manager
		# url / file_name / download_dir / record_id 等，用于失败时写入外部日志
		self.task_meta = task_meta if task_meta else {}
		self.is_running = True
		self.timer = QTimer()
		self.timer.timeout.connect(self.check_status)
		self.timer.start(500)  # 每500ms检查一次

	def check_status(self):
		"""检查下载状态"""
		if not self.is_running:
			return

		download = self.aria2_manager.get_download(self.gid)
		if not download:
			return

		status = download.status

		if status == "active":
			# 下载中
			if download.total_length > 0:
				progress = int((download.completed_length / download.total_length) * 100)
				self.progress.emit(self.task_id, progress)

				# 显示速度信息
				speed_mb = download.download_speed / 1024 / 1024
				self.status_update.emit(self.task_id, t('downloading_speed', speed=speed_mb))

		elif status == "complete":
			# 下载完成
			self.progress.emit(self.task_id, 100)
			self.status_update.emit(self.task_id, t('completed'))
			self.stop()
			self.finished.emit(self.task_id)

		elif status == "error":
			# 下载失败
			error_msg = download.error_message or "Unknown error"
			self.aria2_manager.recover_from_tls_error(error_msg)
			append_aria2_failure_log(
				"gui_monitor",
				"aria2_error",
				gid=self.gid,
				url=str(self.task_meta.get("url", "")),
				download_dir=str(self.task_meta.get("download_dir", "")),
				file_name=str(self.task_meta.get("file_name", "")),
				record_id=str(self.task_meta.get("record_id", "")),
				detail=error_msg,
				extra_formatter=lambda d=download: f"completed={getattr(d, 'completed_length', 0)} total={getattr(d, 'total_length', 0)}",
			)
			self.status_update.emit(self.task_id, t('download_failed', error=error_msg))
			self.stop()
			self.finished.emit(self.task_id)

		elif status == "removed":
			# 任务被移除
			err_line = getattr(download, "error_message", None) or ""
			append_aria2_failure_log(
				"gui_monitor",
				"aria2_removed",
				gid=self.gid,
				url=str(self.task_meta.get("url", "")),
				download_dir=str(self.task_meta.get("download_dir", "")),
				file_name=str(self.task_meta.get("file_name", "")),
				record_id=str(self.task_meta.get("record_id", "")),
				detail=err_line or "aria2 任务状态为 removed（可能被取消或会话结束）",
			)
			self.status_update.emit(self.task_id, t('task_cancelled'))
			self.stop()
			self.finished.emit(self.task_id)

	def stop(self):
		"""停止监控"""
		self.is_running = False
		self.timer.stop()


class Aria2SettingsDialog(QDialog):
	"""aria2 下载设置对话框"""
	def __init__(self, parent=None):
		super().__init__(parent)
		self.setWindowTitle(t('aria2_settings_title'))
		self.resize(450, 300)
		self.config = load_config()
		self.initUI()

	def _create_hint_label(self, text):
		"""创建提示标签"""
		hint_label = QLabel(text)
		hint_label.setStyleSheet("color: gray; font-size: 11px; margin-left: 10px; margin-bottom: 8px;")
		hint_label.setWordWrap(True)
		return hint_label

	def initUI(self):
		layout = QVBoxLayout(self)

		# 最大并发下载数
		concurrent_layout = QHBoxLayout()
		concurrent_label = QLabel(t('aria2_max_concurrent'))
		self.concurrent_spin = QSpinBox()
		self.concurrent_spin.setRange(1, 50)
		self.concurrent_spin.setValue(int(self.config.get('aria2', 'max_concurrent_downloads')))
		concurrent_layout.addWidget(concurrent_label)
		concurrent_layout.addWidget(self.concurrent_spin)
		concurrent_layout.addStretch()
		layout.addLayout(concurrent_layout)
		layout.addWidget(self._create_hint_label(t('aria2_max_concurrent_hint')))

		# 全局速度限制
		speed_layout = QHBoxLayout()
		speed_label = QLabel(t('aria2_speed_limit'))
		self.speed_spin = QSpinBox()
		self.speed_spin.setRange(0, 1000)
		self.speed_spin.setValue(int(self.config.get('aria2', 'max_overall_download_limit')))
		speed_layout.addWidget(speed_label)
		speed_layout.addWidget(self.speed_spin)
		speed_layout.addStretch()
		layout.addLayout(speed_layout)
		layout.addWidget(self._create_hint_label(t('aria2_speed_limit_hint')))

		# 每服务器连接数
		conn_layout = QHBoxLayout()
		conn_label = QLabel(t('aria2_conn_per_server'))
		self.conn_spin = QSpinBox()
		self.conn_spin.setRange(1, 16)
		self.conn_spin.setValue(int(self.config.get('aria2', 'max_connection_per_server')))
		conn_layout.addWidget(conn_label)
		conn_layout.addWidget(self.conn_spin)
		conn_layout.addStretch()
		layout.addLayout(conn_layout)
		layout.addWidget(self._create_hint_label(t('aria2_conn_per_server_hint')))

		# 文件分片数
		split_layout = QHBoxLayout()
		split_label = QLabel(t('aria2_split'))
		self.split_spin = QSpinBox()
		self.split_spin.setRange(1, 16)
		self.split_spin.setValue(int(self.config.get('aria2', 'split')))
		split_layout.addWidget(split_label)
		split_layout.addWidget(self.split_spin)
		split_layout.addStretch()
		layout.addLayout(split_layout)
		layout.addWidget(self._create_hint_label(t('aria2_split_hint')))

		# 超时时间
		timeout_layout = QHBoxLayout()
		timeout_label = QLabel(t('aria2_timeout'))
		self.timeout_spin = QSpinBox()
		self.timeout_spin.setRange(10, 600)
		self.timeout_spin.setValue(int(self.config.get('aria2', 'timeout')))
		timeout_layout.addWidget(timeout_label)
		timeout_layout.addWidget(self.timeout_spin)
		timeout_layout.addStretch()
		layout.addLayout(timeout_layout)
		layout.addWidget(self._create_hint_label(t('aria2_timeout_hint')))

		# pbs.twimg.com 原图 404 兜底重试
		self.pbs_404_retry_checkbox = QCheckBox(t('pbs_404_retry_enabled'))
		self.pbs_404_retry_checkbox.setChecked(self.config.getboolean('download', 'pbs_404_retry_enabled', fallback=True))
		layout.addWidget(self.pbs_404_retry_checkbox)
		layout.addWidget(self._create_hint_label(t('pbs_404_retry_enabled_hint')))

		layout.addStretch()

		# 保存按钮
		self.save_btn = QPushButton(t('aria2_save'))
		self.save_btn.clicked.connect(self.save_settings)
		layout.addWidget(self.save_btn)

		# 状态标签
		self.status_label = QLabel()
		layout.addWidget(self.status_label)

	def save_settings(self):
		"""保存设置并立即应用"""
		# 保存到配置文件
		self.config = update_config({
			'aria2': {
				'max_concurrent_downloads': self.concurrent_spin.value(),
				'max_overall_download_limit': self.speed_spin.value(),
				'max_connection_per_server': self.conn_spin.value(),
				'split': self.split_spin.value(),
				'timeout': self.timeout_spin.value(),
			},
			'download': {
				'pbs_404_retry_enabled': self.pbs_404_retry_checkbox.isChecked(),
			},
		})

		# 桌面窗口自己的 aria2（如果正在运行）立即生效；后台服务由调用方通知它重新读取配置
		apply_global_options(self.config)

		self.status_label.setText(t('aria2_saved'))
		self.status_label.setStyleSheet("color: green;")


class DownloadWindow(QDialog):
	# 自定义信号，用于通知下载完成
	download_completed = Signal()

	def __init__(self, tasks, base_path=None, parent=None):
		super().__init__(parent)
		self.setWindowTitle(t('download_manager_title'))
		self.resize(600, 400)
		self.tasks = tasks
		self.aria2_manager = init_global_aria2_manager()
		self.monitors = []
		self.completed_count = 0
		self.base_path = base_path or os.path.join(os.getcwd(), "downloads")
		self.failed_count = 0  # 失败任务计数
		self.failed_tasks = []  # 失败任务列表，用于重试
		self.hide_completed = True  # 是否隐藏已完成的任务

		# 标记是否已经开始下载
		self.download_started = False

		# 加载配置
		self.config = load_config()
		self.batch_number = self.config.get('download', 'batch_number')

		self.initUI()
		self.center_window()

	def center_window(self):
		"""窗口居中"""
		screen = QScreen.availableGeometry(QApplication.primaryScreen())
		x = (screen.width() - self.width()) // 2
		y = (screen.height() - self.height()) // 2
		self.move(x, y)

	def initUI(self):
		# 主布局
		layout = QVBoxLayout(self)

		# 进度条和标签
		self.progress_label = QLabel(t('preparing_download'))
		self.progress_label.setText(t('tasks_added', count=len(self.tasks), batch=self.batch_number))
		layout.addWidget(self.progress_label)
		self.progress_bar = QProgressBar()
		layout.addWidget(self.progress_bar)

		# 表格初始化
		self.table = QTableWidget(len(self.tasks), 3)
		self.table.setHorizontalHeaderLabels([t('col_url_download'), t('col_progress'), t('col_status')])
		# 设置每列的宽度
		self.table.setColumnWidth(0, 300)  # URL列宽度
		self.table.setColumnWidth(1, 100)  # 进度列宽度
		self.table.setColumnWidth(2, 200)  # 状态列宽度
		for i, task in enumerate(self.tasks):
			self.table.setItem(i, 0, QTableWidgetItem(task['url']))
			self.table.setItem(i, 1, QTableWidgetItem("0%"))
			self.table.setItem(i, 2, QTableWidgetItem(t('waiting')))
		layout.addWidget(self.table)

		# 按钮行
		button_layout = QHBoxLayout()

		# 开始按钮
		self.start_button = QPushButton(t('start_download'))
		self.start_button.clicked.connect(self.start_download)
		button_layout.addWidget(self.start_button)

		# 重试按钮
		self.retry_button = QPushButton(t('retry_failed'))
		self.retry_button.clicked.connect(self.retry_failed_tasks)
		self.retry_button.setEnabled(False)
		button_layout.addWidget(self.retry_button)

		# 设置按钮
		self.settings_button = QPushButton(t('aria2_settings'))
		self.settings_button.clicked.connect(self.open_settings)
		button_layout.addWidget(self.settings_button)

		layout.addLayout(button_layout)

		# 批号和隐藏选项行
		batch_layout = QHBoxLayout()
		batch_label = QLabel(t('batch_label'))
		batch_layout.addWidget(batch_label)
		self.batch_input = QLineEdit(self.batch_number)
		self.batch_input.setMaximumWidth(100)
		self.batch_input.textChanged.connect(self.on_batch_changed)
		batch_layout.addWidget(self.batch_input)

		# 隐藏已完成复选框
		self.hide_completed_checkbox = QCheckBox(t('hide_completed'))
		self.hide_completed_checkbox.setChecked(True)
		self.hide_completed_checkbox.stateChanged.connect(self.toggle_completed_visibility)
		batch_layout.addWidget(self.hide_completed_checkbox)

		batch_layout.addStretch()
		layout.addLayout(batch_layout)

		# 失败提示标签（红色）
		self.failed_label = QLabel()
		self.failed_label.setStyleSheet("color: red; font-weight: bold;")
		self.failed_label.setVisible(False)  # 初始隐藏
		layout.addWidget(self.failed_label)

		# 失败说明标签（白色）
		self.failed_info_label = QLabel(t('failed_info'))
		self.failed_info_label.setStyleSheet("color: white;")
		self.failed_info_label.setWordWrap(True)  # 允许自动换行
		self.failed_info_label.setVisible(False)  # 初始隐藏
		layout.addWidget(self.failed_info_label)

		# 设置对话框的布局
		self.setLayout(layout)
		self.update_start_button_state()

	def on_batch_changed(self, text):
		"""批号改变时更新"""
		self.batch_number = text
		self.progress_label.setText(t('tasks_added', count=len(self.tasks), batch=self.batch_number))

	def update_start_button_state(self):
		# 检查任务队列是否为空
		self.start_button.setEnabled(any(
			self.table.item(i, 2).text() not in [t('completed'), t('task_cancelled')] and
			not self.table.item(i, 2).text().startswith(t('download_failed', error='').split(':')[0])
			for i in range(self.table.rowCount())
		))

	def start_download(self):
		self.start_button.setEnabled(False)
		self.progress_bar.setValue(0)
		self.progress_label.setText(t('adding_tasks'))

		self.batch_input.setEnabled(False)

		# 检查 aria2 是否已启动
		if not self.aria2_manager or not self.aria2_manager.api:
			self.progress_label.setText(t('aria2_not_started'))
			return

		# 标记已开始下载
		self.download_started = True

		# 保存批号到配置
		self.config = update_config({'download': {'batch_number': self.batch_number}})

		# 添加所有下载任务
		self.completed_count = 0
		for i, task in enumerate(self.tasks):
			# 使用新的路径逻辑
			download_dir = get_download_path(self.base_path, task['file_type'], self.batch_number)

			# 确保目录存在
			os.makedirs(download_dir, exist_ok=True)

			# 添加下载任务
			download = self.aria2_manager.add_download(
				task["url"], download_dir, task["file_name"], record_id=str(task.get("record_id", ""))
			)

			if download:
				self.table.setItem(i, 2, QTableWidgetItem(t('added_to_queue')))
				# 创建监控器
				task_meta = {
					"url": task["url"],
					"file_name": task["file_name"],
					"download_dir": download_dir,
					"record_id": task.get("record_id", ""),
				}
				monitor = DownloadMonitor(i, download.gid, self.aria2_manager, task_meta, parent=self)
				monitor.progress.connect(self.update_task_progress)
				monitor.status_update.connect(self.update_task_status)
				monitor.finished.connect(self.on_task_finished)
				self.monitors.append(monitor)
			else:
				self.table.setItem(i, 2, QTableWidgetItem(t('add_failed')))
				self.completed_count += 1

		self.progress_label.setText(t('downloading_progress', completed=0, total=len(self.tasks)))

	def on_task_finished(self, task_id):
		"""任务完成回调"""
		self.completed_count += 1

		# 检查任务是否失败
		status = self.table.item(task_id, 2).text()
		if status.startswith(t('download_failed', error='').split(':')[0]):
			self.failed_count += 1
			# 记录失败的任务以便重试
			self.failed_tasks.append(self.tasks[task_id])
			self.update_failed_label()
		elif status == t('completed'):
			# 下载成功，如果勾选了隐藏已完成则隐藏该行
			if self.hide_completed:
				self.table.setRowHidden(task_id, True)

		# 更新总体进度
		self.update_overall_progress()

		# 检查是否所有任务完成
		if self.completed_count >= len(self.tasks):
			self.all_task_done()

	def update_task_progress(self, task_id, progress):
		"""更新任务进度"""
		self.table.setItem(task_id, 1, QTableWidgetItem(f"{progress}%"))
		self.update_overall_progress()

	def update_task_status(self, task_id, status):
		"""更新任务状态"""
		self.table.setItem(task_id, 2, QTableWidgetItem(status))

	def update_failed_label(self):
		"""更新失败提示标签"""
		if self.failed_count > 0:
			self.failed_label.setText(t('failed_count', count=self.failed_count))
			self.failed_label.setVisible(True)
			self.failed_info_label.setVisible(True)
			# 调整窗口高度以容纳新增的标签，保持宽度不变
			# 计算失败标签需要的额外高度
			extra_height = self.failed_label.sizeHint().height() + self.failed_info_label.sizeHint().height() + 20
			new_height = self.height() + extra_height
			# 限制最大高度为600
			if new_height > 600:
				new_height = 600
			self.resize(self.width(), new_height)
		else:
			self.failed_label.setVisible(False)
			self.failed_info_label.setVisible(False)

	def update_overall_progress(self):
		"""更新总体进度"""
		# 计算已完成和下载中的任务的进度
		total_progress = 0
		valid_count = 0

		for i in range(len(self.tasks)):
			status = self.table.item(i, 2).text()
			# 使用翻译后的文本进行比较
			if not status.startswith(t('download_failed', error='').split(':')[0]) and status != t('add_failed') and status != t('task_cancelled'):
				progress_text = self.table.item(i, 1).text().replace("%", "")
				try:
					total_progress += int(progress_text)
					valid_count += 1
				except:
					pass

		if valid_count > 0:
			overall_progress = int(total_progress / valid_count)
			self.progress_bar.setValue(overall_progress)
			self.progress_label.setText(t('downloading_progress', completed=self.completed_count, total=len(self.tasks)) + f" - {overall_progress}%")

	def all_task_done(self):
		"""所有任务完成"""
		self.progress_bar.setValue(100)
		self.progress_label.setText(t('all_downloads_complete', completed=self.completed_count, total=len(self.tasks)))

		# 停止所有监控器
		for monitor in self.monitors:
			monitor.stop()
		self.monitors.clear()

		# 如果有失败任务，启用重试按钮
		if len(self.failed_tasks) > 0:
			self.retry_button.setEnabled(True)

	def closeEvent(self, event):
		"""窗口关闭事件"""
		# 停止所有监控器
		for monitor in self.monitors:
			monitor.stop()
		self.monitors.clear()

		# 发送下载完成信号（不在这里刷新，等所有dialog关闭后再刷新）
		self.download_completed.emit()

		# 注意：不关闭 aria2c，因为它是全局的，会在主程序关闭时关闭

		event.accept()

	def open_settings(self):
		"""打开aria2设置对话框"""
		dialog = Aria2SettingsDialog(self)
		dialog.exec()
		# 后台服务有自己的 aria2，也要让它读到新设置
		threading.Thread(target=ServiceClient().reload, daemon=True).start()

	def toggle_completed_visibility(self, state):
		"""切换已完成任务的可见性"""
		self.hide_completed = state == 2  # Qt.Checked = 2

		# 遍历所有行，根据状态显示/隐藏
		for i in range(self.table.rowCount()):
			status = self.table.item(i, 2).text()
			if status == t('completed'):
				self.table.setRowHidden(i, self.hide_completed)

	def retry_failed_tasks(self):
		"""重试失败的任务"""
		if not self.failed_tasks:
			return

		# 重置失败计数
		retry_count = len(self.failed_tasks)
		self.progress_label.setText(t('retrying_tasks', count=retry_count))

		# 禁用重试按钮
		self.retry_button.setEnabled(False)

		# 重置计数器
		self.failed_count = 0
		self.completed_count = len(self.tasks) - retry_count

		# 获取失败任务的索引
		failed_task_indices = []
		for failed_task in self.failed_tasks:
			for i, task in enumerate(self.tasks):
				if task['url'] == failed_task['url'] and task['file_name'] == failed_task['file_name']:
					failed_task_indices.append(i)
					break

		# 清空失败任务列表（准备重新收集）
		self.failed_tasks.clear()

		# 重新添加失败的任务
		for i in failed_task_indices:
			task = self.tasks[i]

			# 重置行状态
			self.table.setItem(i, 1, QTableWidgetItem("0%"))
			self.table.setItem(i, 2, QTableWidgetItem(t('waiting')))
			self.table.setRowHidden(i, False)

			# 使用新的路径逻辑
			download_dir = get_download_path(self.base_path, task['file_type'], self.batch_number)

			# 确保目录存在
			os.makedirs(download_dir, exist_ok=True)

			# 添加下载任务
			download = self.aria2_manager.add_download(
				task["url"], download_dir, task["file_name"], record_id=str(task.get("record_id", ""))
			)

			if download:
				self.table.setItem(i, 2, QTableWidgetItem(t('added_to_queue')))
				# 创建监控器
				task_meta = {
					"url": task["url"],
					"file_name": task["file_name"],
					"download_dir": download_dir,
					"record_id": task.get("record_id", ""),
				}
				monitor = DownloadMonitor(i, download.gid, self.aria2_manager, task_meta, parent=self)
				monitor.progress.connect(self.update_task_progress)
				monitor.status_update.connect(self.update_task_status)
				monitor.finished.connect(self.on_task_finished)
				self.monitors.append(monitor)
			else:
				self.table.setItem(i, 2, QTableWidgetItem(t('add_failed')))
				self.completed_count += 1

		# 更新失败标签
		self.update_failed_label()
