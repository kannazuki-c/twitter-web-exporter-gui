# -*- coding: utf-8 -*-
# @Author: 神无月可乐
# @Create at: 2025/12/13 01:18
import os
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QScreen
from PySide6.QtWidgets import (
	QApplication, QMainWindow, QLabel, QVBoxLayout, QWidget,
	QProgressBar, QPushButton, QHBoxLayout,
	QMessageBox, QCheckBox, QFileDialog,
	QComboBox, QGroupBox, QSpinBox, QFrame, QMenu
)

from app_config import load_config, update_config
from aria2_manager import shutdown_global_aria2_manager
from database import TweetDatabase, is_tinydb_file
from downloader import Aria2SettingsDialog
from i18n import t, set_language, get_language, get_available_languages
import src.utils.globals as globals_module
from src.utils.DatabaseViewerDialog import DatabaseViewerDialog
from src.utils.JSONProcessorThread import JSONProcessorThread
from src.utils.MediaDownloadCheckThread import MediaDownloadCheckThread
from src.utils.Migration import MigrationDialog
from src.utils.ProfileImageCacheDialog import ProfileImageCacheDialog
from src.utils.RestorePointManager import RestorePointManager
from src.utils.RestorePointDialog import RestorePointInputDialog, RestorePointListDialog
from src.utils.BackupSettingsDialog import BackupSettingsDialog
from src.utils.AccessControlDialog import AccessControlDialog
from src.utils.BootTaskDialog import BootTaskDialog
from src.utils.ServiceThreads import ServiceActionThread, ServiceMonitorThread
from file_lock import FileLock
from service_client import RUNNING, STARTING, STOPPED, ServiceClient, lock_file_path
from services.access_control import (
	normalize_whitelist_ips, normalize_login_accounts, encode_login_accounts, load_login_accounts, load_anonymous_role,
	ACCOUNTS_CONFIG_KEY, ANONYMOUS_ROLE_CONFIG_KEY
)


class MainWindow(QMainWindow):
	"""控制台：连接后台服务并显示它的状态。关闭窗口不影响服务"""

	def __init__(self):
		super().__init__()
		self.setWindowTitle(t('app_title'))
		self.resize(500, 480)
		self.center_window()

		# 加载配置
		self.config = load_config()

		# 语言选择控件
		lang_layout = QHBoxLayout()
		lang_label = QLabel(t('language'))
		self.lang_combo = QComboBox()
		available_langs = get_available_languages()
		for lang_code, lang_name in available_langs.items():
			self.lang_combo.addItem(lang_name, lang_code)
		# 设置当前语言
		current_lang = get_language()
		index = self.lang_combo.findData(current_lang)
		if index >= 0:
			self.lang_combo.setCurrentIndex(index)
		self.lang_combo.currentIndexChanged.connect(self.on_language_changed)
		lang_layout.addWidget(lang_label)
		lang_layout.addWidget(self.lang_combo)
		
		# "更多"菜单按钮
		self.more_menu_btn = QPushButton(t('more_menu'))
		self.more_menu = QMenu(self)
		self.download_settings_action = self.more_menu.addAction(t('aria2_settings'))
		self.download_settings_action.triggered.connect(self.open_download_settings)
		self.profile_cache_action = self.more_menu.addAction(t('profile_cache_btn'))
		self.profile_cache_action.triggered.connect(self.open_profile_cache_dialog)
		self.backup_settings_action = self.more_menu.addAction(t('backup_settings_menu'))
		self.backup_settings_action.triggered.connect(self.open_backup_settings_dialog)
		self.access_control_action = self.more_menu.addAction(t('access_control_menu'))
		self.access_control_action.triggered.connect(self.open_access_control_dialog)
		self.boot_task_action = self.more_menu.addAction(t('boot_task_menu'))
		self.boot_task_action.triggered.connect(self.open_boot_task_dialog)
		self.more_menu_btn.setMenu(self.more_menu)
		
		# Github 按钮
		self.github_btn = QPushButton("Github")
		self.github_btn.clicked.connect(self.open_github)
		lang_layout.addStretch()
		lang_layout.addWidget(self.more_menu_btn)
		lang_layout.addWidget(self.github_btn)


		# aria2 由后台服务管理，这里只显示它上报的状态
		self.aria2_status_label = QLabel(t('aria2_idle'))
		self.aria2_status_label.setStyleSheet("color: gray;")
		self.aria2_status_label.setAlignment(Qt.AlignCenter)

		# 导入 JSON 按钮和拖放提示
		import_layout = QHBoxLayout()
		import_layout.addStretch()
		self.import_json_btn = QPushButton(t('import_json_btn'))
		self.import_json_btn.clicked.connect(self.import_json_file)
		import_layout.addWidget(self.import_json_btn)
		self.label = QLabel(t('drop_json_hint'))
		import_layout.addWidget(self.label)
		import_layout.addStretch()

		# 插入时反转顺序勾选框
		self.reverse_insert_checkbox = QCheckBox(t('reverse_insert_order'))
		reverse_insert_default = self.config.getboolean('general', 'reverse_insert', fallback=True)
		self.reverse_insert_checkbox.setChecked(reverse_insert_default)
		self.reverse_insert_checkbox.stateChanged.connect(self.on_reverse_insert_changed)
		self.progress_bar = QProgressBar()
		self.progress_bar.setValue(0)
		self.progress_bar.setVisible(False)
		self.open_db_button = QPushButton(t('view_database'))
		self.open_db_button.clicked.connect(self.open_database_viewer)

		# 数据库文件选择控件
		db_layout = QHBoxLayout()
		self.db_label = QLabel(t('main_db_label'))
		self.db_path_label = QLabel(globals_module.main_db_path)
		self.db_path_label.setStyleSheet("color: blue;")
		self.db_select_button = QPushButton(t('switch_btn'))
		self.db_select_button.clicked.connect(self.select_main_db)
		db_layout.addWidget(self.db_label)
		db_layout.addWidget(self.db_path_label)
		db_layout.addWidget(self.db_select_button)
		db_layout.addStretch()

		# deleted 数据库文件选择控件
		ddb_layout = QHBoxLayout()
		self.ddb_label = QLabel(t('deleted_db_label'))
		self.ddb_path_label = QLabel(globals_module.deleted_db_path)
		self.ddb_path_label.setStyleSheet("color: blue;")
		self.ddb_select_button = QPushButton(t('switch_btn'))
		self.ddb_select_button.clicked.connect(self.select_deleted_db)
		ddb_layout.addWidget(self.ddb_label)
		ddb_layout.addWidget(self.ddb_path_label)
		ddb_layout.addWidget(self.ddb_select_button)
		ddb_layout.addStretch()

		# 数据迁移按钮
		self.migrate_button = QPushButton(t('migrate_from_old_data'))
		self.migrate_button.clicked.connect(self.open_migration_dialog)

		# Web 服务器控制面板
		self.web_server_group = QGroupBox(t('web_server_btn'))
		web_server_layout = QVBoxLayout()

		# 第一行：端口和状态指示器
		web_row1 = QHBoxLayout()

		# 状态指示灯
		self.web_status_indicator = QLabel("●")
		self.web_status_indicator.setStyleSheet("color: #666666; font-size: 16px;")
		self.web_status_indicator.setFixedWidth(20)
		web_row1.addWidget(self.web_status_indicator)

		# 状态文本
		self.web_status_label = QLabel(t('web_server_status_off'))
		self.web_status_label.setStyleSheet("color: gray;")
		web_row1.addWidget(self.web_status_label)

		web_row1.addStretch()

		# 端口标签和输入
		self.port_label = QLabel(t('web_server_port_label'))
		web_row1.addWidget(self.port_label)

		self.web_port_spinbox = QSpinBox()
		self.web_port_spinbox.setRange(1024, 65535)
		# 从配置读取端口值（默认5001）
		port_default = self.config.getint('webserver', 'port', fallback=5001)
		self.web_port_spinbox.setValue(port_default)
		self.web_port_spinbox.setFixedWidth(80)
		self.web_port_spinbox.valueChanged.connect(self.on_port_changed)
		web_row1.addWidget(self.web_port_spinbox)

		web_server_layout.addLayout(web_row1)

		# 第二行：允许删除勾选框和自动启动勾选框
		web_row2 = QHBoxLayout()
		self.allow_delete_checkbox = QCheckBox(t('allow_remote_delete'))
		# 从配置读取默认值（默认False）
		allow_delete_default = self.config.getboolean('webserver', 'allow_delete', fallback=False)
		self.allow_delete_checkbox.setChecked(allow_delete_default)
		self.allow_delete_checkbox.stateChanged.connect(self.on_allow_delete_changed)
		web_row2.addWidget(self.allow_delete_checkbox)

		self.auto_start_checkbox = QCheckBox(t('auto_start_web_server'))
		# 从配置读取默认值（默认False）
		auto_start_default = self.config.getboolean('webserver', 'auto_start', fallback=False)
		self.auto_start_checkbox.setChecked(auto_start_default)
		self.auto_start_checkbox.stateChanged.connect(self.on_auto_start_changed)
		web_row2.addWidget(self.auto_start_checkbox)

		web_row2.addStretch()
		web_server_layout.addLayout(web_row2)

		# 第三行：启动/停止按钮
		web_row3 = QHBoxLayout()

		self.web_server_btn = QPushButton(t('web_server_btn'))
		self.web_server_btn.clicked.connect(self.toggle_web_server)
		web_row3.addWidget(self.web_server_btn)

		web_server_layout.addLayout(web_row3)

		# 第三行：访问 URL
		self.web_url_frame = QFrame()
		web_url_layout = QHBoxLayout()
		web_url_layout.setContentsMargins(0, 0, 0, 0)

		self.web_url_label = QLabel("")
		self.web_url_label.setStyleSheet("color: #3B82F6; font-weight: bold;")
		self.web_url_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
		web_url_layout.addWidget(self.web_url_label)

		self.restart_web_btn = QPushButton(t('web_server_restart'))
		self.restart_web_btn.setFixedWidth(60)
		self.restart_web_btn.clicked.connect(self.restart_web_server)
		self.restart_web_btn.setVisible(False)  # 仅在服务器已启动后显示
		web_url_layout.addWidget(self.restart_web_btn)

		self.open_url_btn = QPushButton(t('web_server_open_url'))
		self.open_url_btn.setFixedWidth(60)
		self.open_url_btn.clicked.connect(self.open_web_url)
		web_url_layout.addWidget(self.open_url_btn)

		self.copy_url_btn = QPushButton(t('web_server_copy_url'))
		self.copy_url_btn.setFixedWidth(80)
		self.copy_url_btn.clicked.connect(self.copy_web_url)
		web_url_layout.addWidget(self.copy_url_btn)

		self.web_url_frame.setLayout(web_url_layout)
		self.web_url_frame.setVisible(False)
		web_server_layout.addWidget(self.web_url_frame)

		# 服务进程信息：PID、内存、运行时长
		self.service_detail_label = QLabel("")
		self.service_detail_label.setStyleSheet("color: gray;")
		web_server_layout.addWidget(self.service_detail_label)

		self.service_hint_label = QLabel(t('service_detached_hint'))
		self.service_hint_label.setStyleSheet("color: gray;")
		self.service_hint_label.setWordWrap(True)
		web_server_layout.addWidget(self.service_hint_label)

		self.web_server_group.setLayout(web_server_layout)

		# 媒体检查状态容器（使用 QGroupBox 以匹配原生系统样式）
		self.media_check_group = QGroupBox(t('media_check_title'))
		media_check_layout = QHBoxLayout()

		# 状态指示灯
		self.media_check_indicator = QLabel("●")
		self.media_check_indicator.setFixedWidth(20)
		media_check_layout.addWidget(self.media_check_indicator)

		# 状态标签
		self.media_check_label = QLabel(t('media_check_checking'))
		self.media_check_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
		media_check_layout.addWidget(self.media_check_label, 1)

		# 刷新按钮
		self.media_check_refresh_btn = QPushButton(t('media_check_refresh'))
		self.media_check_refresh_btn.clicked.connect(self.check_undownloaded_media)
		media_check_layout.addWidget(self.media_check_refresh_btn)

		self.media_check_group.setLayout(media_check_layout)
		self.media_check_group.setVisible(False)  # 默认隐藏
		# 默认样式（检查中 - 灰色）
		self._media_check_state = 'checking'  # 保存当前状态
		self._update_media_check_style('checking')

		# 视频缩略图任务容器
		self.thumbnail_task_group = QGroupBox(t('thumbnail_task_title'))
		thumbnail_layout = QVBoxLayout()

		# 第一行：状态灯 + 状态文本 + 数量
		thumbnail_row1 = QHBoxLayout()
		self.thumbnail_task_indicator = QLabel("●")
		self.thumbnail_task_indicator.setFixedWidth(20)
		thumbnail_row1.addWidget(self.thumbnail_task_indicator)

		self.thumbnail_task_label = QLabel(t('thumbnail_task_state_idle'))
		self.thumbnail_task_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
		thumbnail_row1.addWidget(self.thumbnail_task_label, 1)

		self.thumbnail_task_count_label = QLabel(
			t('thumbnail_task_count', done=0, total=0, queued=0, processing=0, failed=0)
		)
		self.thumbnail_task_count_label.setStyleSheet("color: gray;")
		thumbnail_row1.addWidget(self.thumbnail_task_count_label)
		thumbnail_layout.addLayout(thumbnail_row1)

		# 第二行：进度条
		self.thumbnail_task_progress = QProgressBar()
		self.thumbnail_task_progress.setRange(0, 100)
		self.thumbnail_task_progress.setValue(0)
		thumbnail_layout.addWidget(self.thumbnail_task_progress)

		# 第三行：控制按钮
		thumbnail_row2 = QHBoxLayout()
		self.thumbnail_start_btn = QPushButton(t('thumbnail_task_start'))
		self.thumbnail_start_btn.clicked.connect(self.start_thumbnail_tasks)
		thumbnail_row2.addWidget(self.thumbnail_start_btn)

		self.thumbnail_pause_btn = QPushButton(t('thumbnail_task_pause'))
		self.thumbnail_pause_btn.clicked.connect(self.pause_thumbnail_tasks)
		thumbnail_row2.addWidget(self.thumbnail_pause_btn)

		self.thumbnail_resume_btn = QPushButton(t('thumbnail_task_resume'))
		self.thumbnail_resume_btn.clicked.connect(self.resume_thumbnail_tasks)
		thumbnail_row2.addWidget(self.thumbnail_resume_btn)

		self.thumbnail_stop_btn = QPushButton(t('thumbnail_task_stop'))
		self.thumbnail_stop_btn.clicked.connect(self.stop_thumbnail_tasks)
		thumbnail_row2.addWidget(self.thumbnail_stop_btn)

		self.thumbnail_delete_btn = QPushButton(t('thumbnail_task_delete'))
		self.thumbnail_delete_btn.clicked.connect(self.delete_thumbnail_tasks)
		thumbnail_row2.addWidget(self.thumbnail_delete_btn)

		thumbnail_layout.addLayout(thumbnail_row2)
		self.thumbnail_task_group.setLayout(thumbnail_layout)
		self.thumbnail_task_group.setVisible(False)
		self._thumbnail_task_state = 'idle'
		self._update_thumbnail_task_style('idle', t('thumbnail_task_state_idle'))
		self._set_thumbnail_buttons_enabled('idle', 0)

		# 还原点管理器
		self.restore_point_manager = RestorePointManager()

		# 还原点容器
		self.restore_point_group = QGroupBox(t('restore_point_group'))
		restore_point_layout = QHBoxLayout()

		# 自动创建还原点勾选框
		self.auto_restore_checkbox = QCheckBox(t('restore_point_auto_create'))
		# 从配置读取默认值
		auto_restore_default = self.config.getboolean('restore_point', 'auto_create', fallback=False)
		self.auto_restore_checkbox.setChecked(auto_restore_default)
		self.auto_restore_checkbox.stateChanged.connect(self.on_auto_restore_changed)
		restore_point_layout.addWidget(self.auto_restore_checkbox)

		restore_point_layout.addStretch()

		# 创建还原点按钮
		self.create_restore_btn = QPushButton(t('restore_point_create_btn'))
		self.create_restore_btn.clicked.connect(lambda: self.create_restore_point(show_dialog=True))
		restore_point_layout.addWidget(self.create_restore_btn)

		# 从还原点还原按钮
		self.restore_from_btn = QPushButton(t('restore_point_restore_btn'))
		self.restore_from_btn.clicked.connect(self.restore_from_point)
		restore_point_layout.addWidget(self.restore_from_btn)

		self.restore_point_group.setLayout(restore_point_layout)

		layout = QVBoxLayout()
		layout.addLayout(lang_layout)
		layout.addWidget(self.aria2_status_label)
		layout.addLayout(db_layout)
		layout.addLayout(ddb_layout)
		layout.addLayout(import_layout)
		reverse_layout = QHBoxLayout()
		reverse_layout.addStretch()
		reverse_layout.addWidget(self.reverse_insert_checkbox)
		reverse_layout.addStretch()
		layout.addLayout(reverse_layout)
		layout.addWidget(self.progress_bar)
		layout.addWidget(self.restore_point_group)
		layout.addWidget(self.web_server_group)
		layout.addWidget(self.media_check_group)
		layout.addWidget(self.thumbnail_task_group)
		layout.addWidget(self.migrate_button)
		layout.addWidget(self.open_db_button)

		container = QWidget()
		container.setLayout(layout)
		self.setCentralWidget(container)

		self.setAcceptDrops(True)
		self.thread = None

		# 媒体下载检测线程
		self._media_check_thread = None

		# 后台服务
		self.service = ServiceClient()
		self._service_state = STOPPED
		self._applied_state = STOPPED  # 界面当前显示的状态；操作进行中为 None
		self._service_url = ""
		self._service_status = {}
		self._service_unresponsive = False
		self._service_busy = False  # 正在执行启动、停止等操作
		self._service_starting_by_us = False
		self._service_actions = set()
		self._service_monitor = ServiceMonitorThread(self.service)
		self._service_monitor.updated.connect(self.on_service_update)
		self._service_monitor.start()

		# 检查是否有旧数据需要迁移
		QTimer.singleShot(1000, self.check_migration_needed)

		# 检查是否需要自动启动后台服务
		QTimer.singleShot(1500, self.check_auto_start_web_server)

	def on_language_changed(self, index):
		"""语言切换事件"""
		lang_code = self.lang_combo.itemData(index)
		set_language(lang_code)
		# 保存到配置
		self.config = update_config({'general': {'language': lang_code}})
		# 刷新界面文本
		self.refresh_ui_text()

	def open_github(self):
		"""在浏览器中打开 Github 仓库"""
		import webbrowser
		webbrowser.open("https://github.com/kannazuki-c/twitter-web-exporter-gui")

	def open_download_settings(self):
		"""打开下载设置对话框"""
		dialog = Aria2SettingsDialog(self)
		dialog.exec()
		self.run_service_action(self.service.reload)

	def refresh_ui_text(self):
		"""刷新界面文本"""
		self.setWindowTitle(t('app_title'))
		self.import_json_btn.setText(t('import_json_btn'))
		self.label.setText(t('drop_json_hint'))
		self.open_db_button.setText(t('view_database'))
		self.db_label.setText(t('main_db_label'))
		self.ddb_label.setText(t('deleted_db_label'))
		self.db_select_button.setText(t('switch_btn'))
		self.ddb_select_button.setText(t('switch_btn'))
		self.migrate_button.setText(t('migrate_from_old_data'))
		# 更新"更多"菜单按钮和菜单项
		self.more_menu_btn.setText(t('more_menu'))
		self.download_settings_action.setText(t('aria2_settings'))
		self.profile_cache_action.setText(t('profile_cache_btn'))
		self.backup_settings_action.setText(t('backup_settings_menu'))
		self.access_control_action.setText(t('access_control_menu'))
		self.boot_task_action.setText(t('boot_task_menu'))
		# 更新 aria2 状态
		self._update_aria2_label()
		# 更新 Web 服务器 UI
		self.web_server_group.setTitle(t('web_server_btn'))
		self.service_hint_label.setText(t('service_detached_hint'))
		self._apply_service_state()
		self.open_url_btn.setText(t('web_server_open_url'))
		self.copy_url_btn.setText(t('web_server_copy_url'))
		self.restart_web_btn.setText(t('web_server_restart'))
		# 更新端口标签
		self.port_label.setText(t('web_server_port_label'))
		# 更新复选框文本
		self.allow_delete_checkbox.setText(t('allow_remote_delete'))
		self.auto_start_checkbox.setText(t('auto_start_web_server'))
		# 更新媒体检查组标题和刷新按钮
		self.media_check_group.setTitle(t('media_check_title'))
		self.media_check_refresh_btn.setText(t('media_check_refresh'))
		# 更新媒体检查状态文本
		self._update_media_check_style(self._media_check_state)
		# 更新缩略图任务面板
		self.thumbnail_task_group.setTitle(t('thumbnail_task_title'))
		self.thumbnail_start_btn.setText(t('thumbnail_task_start'))
		self.thumbnail_pause_btn.setText(t('thumbnail_task_pause'))
		self.thumbnail_resume_btn.setText(t('thumbnail_task_resume'))
		self.thumbnail_stop_btn.setText(t('thumbnail_task_stop'))
		self.thumbnail_delete_btn.setText(t('thumbnail_task_delete'))
		self._update_thumbnail_task_style(
			self._thumbnail_task_state,
			self._thumbnail_state_to_text(self._thumbnail_task_state)
		)
		# 更新还原点 UI
		self.restore_point_group.setTitle(t('restore_point_group'))
		self.auto_restore_checkbox.setText(t('restore_point_auto_create'))
		self.create_restore_btn.setText(t('restore_point_create_btn'))
		self.restore_from_btn.setText(t('restore_point_restore_btn'))
		# 更新插入反转勾选框文本
		self.reverse_insert_checkbox.setText(t('reverse_insert_order'))

	# 更新语言标签
	# 注意：语言下拉框本身不需要更新，因为语言名称是固定的

	def center_window(self):
		screen = QScreen.availableGeometry(QApplication.primaryScreen())
		x = (screen.width() - self.width()) // 2
		y = (screen.height() - self.height()) // 2
		self.move(x, y)

	def closeEvent(self, event):
		"""窗口关闭事件：只结束窗口自己的线程，后台服务继续运行"""
		self._service_monitor.requestInterruption()
		self._service_monitor.wait(3000)
		for action in list(self._service_actions):
			action.wait(5000)
		# 只有在这个窗口里打开过下载窗口时才有属于窗口的 aria2
		shutdown_global_aria2_manager()
		event.accept()

	def dragEnterEvent(self, event):
		if event.mimeData().hasUrls():
			event.accept()
		else:
			event.ignore()

	def dropEvent(self, event):
		urls = event.mimeData().urls()
		if urls:
			file_path = urls[0].toLocalFile()
			if file_path.endswith(".json"):
				self.process_json(file_path)
			else:
				self.label.setText(t('drop_json_file'))

	def import_json_file(self):
		"""通过文件对话框选择 JSON 文件导入"""
		file_path, _ = QFileDialog.getOpenFileName(
			self,
			t('import_json_btn'),
			os.getcwd(),
			"JSON Files (*.json);;All Files (*.*)"
		)
		if file_path:
			self.process_json(file_path)

	def process_json(self, file_path):
		# 如果需要，自动创建还原点
		if not self.auto_create_restore_point_if_needed():
			# 还原点创建失败，询问用户是否继续
			reply = QMessageBox.question(
				self,
				t('error'),
				t('restore_point_failed', error='') + '\n\n' + t('restore_point_continue_import'),
				QMessageBox.Yes | QMessageBox.No,
				QMessageBox.No
			)
			if reply == QMessageBox.No:
				return

		reverse_insert = self.reverse_insert_checkbox.isChecked()
		self.thread = JSONProcessorThread(file_path, reverse_insert=reverse_insert)
		self.thread.progress.connect(self.update_progress)
		self.thread.completed.connect(self.on_processing_completed)

		self.progress_bar.setValue(0)
		self.progress_bar.setVisible(True)
		self.label.setText(t('processing_json'))

		self.thread.start()

	def update_progress(self, value):
		self.progress_bar.setValue(value)

	def on_processing_completed(self, new_entries):
		self.progress_bar.setVisible(False)
		if new_entries == -1:
			self.label.setText(t('json_error'))
		else:
			self.label.setText(t('process_complete', count=new_entries))
			# 如果服务正在运行，检测是否有未下载的媒体
			if self.is_service_running():
				self.check_undownloaded_media()

	def select_main_db(self):
		"""选择主数据库文件"""
		file_path, _ = QFileDialog.getSaveFileName(
			self,
			t('select_main_db_title'),
			os.getcwd(),
			t('db_filter')
		)

		if file_path:
			# 如果用户没有输入扩展名，自动添加 .sqlite
			if not file_path.endswith('.sqlite'):
				file_path += '.sqlite'

			# TweetDatabase 会创建文件，必须在实例化之前判断
			existed = os.path.exists(file_path)

			# 更新全局数据库实例（路径也要同步，还原点按路径备份）
			globals_module.db.close()
			globals_module.db = TweetDatabase(file_path)
			globals_module.main_db_path = file_path

			self.config = update_config({'database': {'main_db': file_path}})

			# 更新显示
			self.db_path_label.setText(file_path)

			if existed:
				QMessageBox.information(self, t('switch_success'), t('switched_to_db', path=file_path))
			else:
				QMessageBox.information(self, t('create_success'), t('created_db', path=file_path))

	def select_deleted_db(self):
		"""选择删除数据库文件"""
		file_path, _ = QFileDialog.getSaveFileName(
			self,
			t('select_deleted_db_title'),
			os.getcwd(),
			t('db_filter')
		)

		if file_path:
			# 如果用户没有输入扩展名，自动添加 .sqlite
			if not file_path.endswith('.sqlite'):
				file_path += '.sqlite'

			# TweetDatabase 会创建文件，必须在实例化之前判断
			existed = os.path.exists(file_path)

			# 更新全局数据库实例（路径也要同步，还原点按路径备份）
			globals_module.ddb.close()
			globals_module.ddb = TweetDatabase(file_path)
			globals_module.deleted_db_path = file_path

			self.config = update_config({'database': {'deleted_db': file_path}})

			# 更新显示
			self.ddb_path_label.setText(file_path)

			if existed:
				QMessageBox.information(self, t('switch_success'), t('switched_to_db', path=file_path))
			else:
				QMessageBox.information(self, t('create_success'), t('created_db', path=file_path))

	def check_migration_needed(self):
		"""检查是否有旧数据需要迁移"""
		old_main_db = self.config.get('database', 'main_db')
		old_deleted_db = self.config.get('database', 'deleted_db')

		tinydb_files = []
		if is_tinydb_file(old_main_db):
			tinydb_files.append(old_main_db)
		if is_tinydb_file(old_deleted_db):
			tinydb_files.append(old_deleted_db)

		if tinydb_files:
			reply = QMessageBox.question(
				self,
				t('migration_detected_title'),
				t('migration_detected_msg', files='\n'.join(tinydb_files)),
				QMessageBox.Yes | QMessageBox.No,
				QMessageBox.Yes
			)
			if reply == QMessageBox.Yes:
				self.open_migration_dialog()

	def open_migration_dialog(self):
		"""打开数据迁移对话框"""
		dialog = MigrationDialog(self)
		dialog.exec()

	def get_access_control_settings(self) -> tuple[bool, list[str], bool, list[dict]]:
		"""读取访问控制配置"""
		whitelist_enabled = self.config.getboolean('webserver', 'access_whitelist_enabled', fallback=False)
		raw_ips = self.config.get('webserver', 'access_whitelist_ips', fallback='')
		whitelist_ips = normalize_whitelist_ips(raw_ips)
		login_enabled = self.config.getboolean('webserver', 'access_login_enabled', fallback=False)
		login_accounts = load_login_accounts(self.config)
		return whitelist_enabled, whitelist_ips, login_enabled, login_accounts

	def save_access_control_settings(
		self,
		whitelist_enabled: bool,
		whitelist_ips: list[str],
		login_enabled: bool,
		login_accounts: list[dict],
		anonymous_role: str
	):
		"""保存访问控制配置并在运行中热更新"""
		normalized_ips = normalize_whitelist_ips(whitelist_ips)
		normalized_accounts = normalize_login_accounts(login_accounts)
		self.config = update_config({'webserver': {
			'access_whitelist_enabled': bool(whitelist_enabled),
			'access_whitelist_ips': ','.join(normalized_ips),
			'access_login_enabled': bool(login_enabled),
			ACCOUNTS_CONFIG_KEY: encode_login_accounts(normalized_accounts),
			ANONYMOUS_ROLE_CONFIG_KEY: anonymous_role,
		}})

		self.run_service_action(self.service.reload)

	def is_service_running(self) -> bool:
		return self._service_state == RUNNING

	def run_service_action(self, action, on_completed=None):
		"""在后台线程里执行一次服务操作"""
		thread = ServiceActionThread(action)
		self._service_actions.add(thread)
		if on_completed:
			thread.completed.connect(on_completed)
		thread.finished.connect(lambda: self._service_actions.discard(thread))
		thread.finished.connect(thread.deleteLater)
		thread.start()

	def check_auto_start_web_server(self):
		"""配置了随程序启动时，打开窗口发现服务没运行就启动它"""
		if self.config.getboolean('webserver', 'auto_start', fallback=False) and self._service_state == STOPPED:
			self.start_service()

	def _begin_service_action(self, status_text: str):
		"""操作期间界面保持“进行中”，操作结束后由下一次状态查询决定显示什么"""
		self._service_busy = True
		self._applied_state = None
		self.update_web_server_ui_starting(status_text)
		self.web_server_btn.setEnabled(False)

	def start_service(self):
		self._service_starting_by_us = True
		self._begin_service_action(t('web_server_starting'))
		self.run_service_action(self.service.start, self._on_service_action_done)

	def _confirm_interrupting_jobs(self) -> bool:
		"""下载、备份等任务进行中时，停止服务前先确认"""
		jobs = self._service_status.get('active_jobs') or []
		if not jobs:
			return True
		reply = QMessageBox.question(
			self, t('service_stop_confirm_title'),
			t('service_stop_confirm_msg', jobs=', '.join(t(f'service_job_{job}') for job in jobs)),
			QMessageBox.Yes | QMessageBox.No, QMessageBox.No
		)
		return reply == QMessageBox.Yes

	def toggle_web_server(self):
		"""切换后台服务状态"""
		if self._service_state == STOPPED:
			self.start_service()
			return
		if not self._confirm_interrupting_jobs():
			return
		self._begin_service_action(t('service_stopping'))
		self.run_service_action(self.service.stop, self._on_service_action_done)

	def restart_web_server(self):
		"""一键重启后台服务"""
		if not self.is_service_running() or not self._confirm_interrupting_jobs():
			return
		self._service_starting_by_us = True
		self._begin_service_action(t('web_server_starting'))
		self.run_service_action(self.service.restart, self._on_service_action_done)

	def _on_service_action_done(self, ok: bool, error: str):
		self._service_busy = False
		self.web_server_btn.setEnabled(True)
		if not ok:
			self._service_starting_by_us = False
			QMessageBox.warning(self, t('error'), t('web_server_error', error=error))

	def on_service_update(self, update: dict):
		"""收到一次服务状态"""
		state = update['state']
		self._service_state = state
		# 服务一时没响应时保留上一次的详情，比如正在进行的任务：停止前的确认要用到它
		self._service_unresponsive = bool(update.get('stale'))
		if not self._service_unresponsive:
			self._service_status = update.get('status') or {}
		if self._service_status.get('url'):
			self._service_url = self._service_status['url']

		self._update_aria2_label()
		self._update_service_detail()
		if self._service_busy:
			return

		became_running = state == RUNNING and self._applied_state != RUNNING
		if state != self._applied_state:
			self._apply_service_state()
		if state == RUNNING:
			if self._service_status.get('thumbnail'):
				self._apply_thumbnail_status(self._service_status['thumbnail'])
			if became_running:
				self._service_starting_by_us = False
				self.check_undownloaded_media()
		elif state == STOPPED and self._service_starting_by_us:
			# 进程起来过又退出了，比如端口被占用
			self._service_starting_by_us = False
			error = update.get('error') or t('service_start_failed_log')
			QMessageBox.warning(self, t('error'), t('web_server_error', error=error))

	def _apply_service_state(self):
		self._applied_state = self._service_state
		if self._service_state == RUNNING:
			self.update_web_server_ui(True, self._service_url)
		elif self._service_state == STARTING:
			self.update_web_server_ui_starting(t('web_server_building_cache'))
		else:
			self.update_web_server_ui(False)

	def _update_aria2_label(self):
		if self._service_status.get('aria2'):
			self.aria2_status_label.setText(t('aria2_started'))
			self.aria2_status_label.setStyleSheet("color: green;")
		else:
			self.aria2_status_label.setText(t('aria2_idle'))
			self.aria2_status_label.setStyleSheet("color: gray;")

	def _update_service_detail(self):
		status = self._service_status
		if not status:
			self.service_detail_label.setText("")
			return
		minutes = int(max(0, time.time() - status.get('started_at', time.time())) // 60)
		text = t(
			'service_detail', pid=status.get('pid', ''), memory=status.get('memory_mb', 0),
			hours=minutes // 60, minutes=minutes % 60
		)
		if self._service_unresponsive:
			text += ' · ' + t('service_unresponsive')
		self.service_detail_label.setText(text)

	def on_allow_delete_changed(self, state):
		"""允许删除状态改变时保存配置并更新服务器"""
		# 使用 isChecked() 方法获取当前状态，更可靠
		allow_delete = self.allow_delete_checkbox.isChecked()

		self.config = update_config({'webserver': {'allow_delete': allow_delete}})

		# 如果服务正在运行，让它重新读取设置
		self.run_service_action(self.service.reload)

	def on_auto_start_changed(self, state):
		"""自动启动状态改变时保存配置"""
		auto_start = self.auto_start_checkbox.isChecked()

		self.config = update_config({'webserver': {'auto_start': auto_start}})

	def on_port_changed(self, value):
		"""端口改变时保存配置"""
		self.config = update_config({'webserver': {'port': value}})

	def on_reverse_insert_changed(self, state):
		"""插入时反转顺序状态改变时保存配置"""
		reverse_insert = self.reverse_insert_checkbox.isChecked()

		self.config = update_config({'general': {'reverse_insert': reverse_insert}})

	def update_web_server_ui_starting(self, status_text: str):
		"""更新 Web 服务器 UI 为启动中状态（黄灯）"""
		self.web_status_indicator.setStyleSheet("color: #EAB308; font-size: 16px;")  # 黄色
		self.web_status_label.setText(status_text)
		self.web_status_label.setStyleSheet("color: #EAB308;")
		self.web_server_btn.setText(t('web_server_stop_btn'))
		self.web_server_btn.setEnabled(True)  # 允许用户取消启动
		self.web_port_spinbox.setEnabled(False)
		self.restart_web_btn.setVisible(False)
		self.restart_web_btn.setEnabled(False)
		self.open_url_btn.setEnabled(False)
		self.copy_url_btn.setEnabled(False)
		self.web_url_label.setText(self._service_url)
		self.web_url_frame.setVisible(True)
		# 禁用数据库切换按钮
		self.db_select_button.setEnabled(False)
		self.ddb_select_button.setEnabled(False)

	def update_web_server_ui(self, running: bool, url: str = ""):
		"""更新 Web 服务器 UI 状态"""
		if running:
			self.web_status_indicator.setStyleSheet("color: #22C55E; font-size: 16px;")  # 绿色
			self.web_status_label.setText(t('web_server_status_on'))
			self.web_status_label.setStyleSheet("color: #22C55E;")
			self.web_server_btn.setText(t('web_server_stop_btn'))
			self.web_server_btn.setEnabled(True)
			self.web_port_spinbox.setEnabled(False)
			self.restart_web_btn.setVisible(True)
			self.restart_web_btn.setEnabled(True)
			self.open_url_btn.setEnabled(True)
			self.copy_url_btn.setEnabled(True)
			self.web_url_label.setText(url)
			self.web_url_frame.setVisible(True)
			# 禁用数据库切换按钮
			self.db_select_button.setEnabled(False)
			self.ddb_select_button.setEnabled(False)
			self.thumbnail_task_group.setVisible(True)
		else:
			self.web_status_indicator.setStyleSheet("color: #666666; font-size: 16px;")  # 灰色
			self.web_status_label.setText(t('web_server_status_off'))
			self.web_status_label.setStyleSheet("color: gray;")
			self.web_server_btn.setText(t('web_server_btn'))
			self.web_server_btn.setEnabled(True)
			self.web_port_spinbox.setEnabled(True)
			self.restart_web_btn.setVisible(False)
			self.restart_web_btn.setEnabled(False)
			self.open_url_btn.setEnabled(True)
			self.copy_url_btn.setEnabled(True)
			self.web_url_label.setText("")
			self.web_url_frame.setVisible(False)
			# 启用数据库切换按钮
			self.db_select_button.setEnabled(True)
			self.ddb_select_button.setEnabled(True)
			self._reset_thumbnail_panel()

	def open_web_url(self):
		"""在浏览器中打开 Web 服务器 URL"""
		import webbrowser
		if self._service_url:
			webbrowser.open(self._service_url)

	def copy_web_url(self):
		"""复制 Web 服务器 URL 到剪贴板"""
		if self._service_url:
			clipboard = QApplication.clipboard()
			clipboard.setText(self._service_url)
			# 短暂改变按钮文本作为反馈
			self.copy_url_btn.setText("✓")
			QTimer.singleShot(1000, lambda: self.copy_url_btn.setText(t('web_server_copy_url')))

	def _thumbnail_state_to_text(self, state: str) -> str:
		"""将缩略图任务状态映射到国际化文本"""
		mapping = {
			'idle': t('thumbnail_task_state_idle'),
			'running': t('thumbnail_task_state_running'),
			'paused': t('thumbnail_task_state_paused'),
			'stopped': t('thumbnail_task_state_stopped'),
			'completed': t('thumbnail_task_state_completed'),
			'error': t('thumbnail_task_state_error')
		}
		return mapping.get(state, t('thumbnail_task_state_idle'))

	def _update_thumbnail_task_style(self, state: str, label_text: str):
		"""更新缩略图任务状态样式"""
		self._thumbnail_task_state = state
		self.thumbnail_task_label.setText(label_text)
		if state == 'running':
			self.thumbnail_task_indicator.setStyleSheet("color: #3B82F6; font-size: 16px;")
			self.thumbnail_task_label.setStyleSheet("color: #3B82F6;")
		elif state == 'paused':
			self.thumbnail_task_indicator.setStyleSheet("color: #EAB308; font-size: 16px;")
			self.thumbnail_task_label.setStyleSheet("color: #EAB308;")
		elif state == 'completed':
			self.thumbnail_task_indicator.setStyleSheet("color: #22C55E; font-size: 16px;")
			self.thumbnail_task_label.setStyleSheet("color: #22C55E;")
		elif state == 'error':
			self.thumbnail_task_indicator.setStyleSheet("color: #EF4444; font-size: 16px;")
			self.thumbnail_task_label.setStyleSheet("color: #EF4444;")
		elif state == 'stopped':
			self.thumbnail_task_indicator.setStyleSheet("color: #9CA3AF; font-size: 16px;")
			self.thumbnail_task_label.setStyleSheet("color: #9CA3AF;")
		else:
			self.thumbnail_task_indicator.setStyleSheet("color: #666666; font-size: 16px;")
			self.thumbnail_task_label.setStyleSheet("color: gray;")

	def _set_thumbnail_buttons_enabled(self, state: str, total: int):
		"""根据状态控制缩略图任务按钮可用性"""
		running = state == 'running'
		paused = state == 'paused'
		has_tasks = total > 0
		self.thumbnail_start_btn.setEnabled(not running)
		self.thumbnail_pause_btn.setEnabled(running)
		self.thumbnail_resume_btn.setEnabled(paused)
		self.thumbnail_stop_btn.setEnabled(running or paused)
		self.thumbnail_delete_btn.setEnabled(has_tasks)

	def _execute_thumbnail_action(self, endpoint: str, action_text: str, payload: dict | None = None):
		"""执行缩略图任务控制动作"""
		if not self.is_service_running():
			QMessageBox.warning(self, t('error'), t('thumbnail_task_server_required'))
			return

		def on_completed(ok, error):
			# 成功时界面由下一次状态查询刷新
			if not ok:
				QMessageBox.warning(self, t('error'), t('thumbnail_task_action_failed', action=action_text, error=error or action_text))

		self.run_service_action(
			lambda: self.service.request(endpoint, method='POST', payload=payload, timeout=8.0), on_completed
		)

	def start_thumbnail_tasks(self):
		self._execute_thumbnail_action('/api/thumbnail/start', t('thumbnail_task_start'))

	def pause_thumbnail_tasks(self):
		self._execute_thumbnail_action('/api/thumbnail/pause', t('thumbnail_task_pause'))

	def resume_thumbnail_tasks(self):
		self._execute_thumbnail_action('/api/thumbnail/resume', t('thumbnail_task_resume'))

	def stop_thumbnail_tasks(self):
		self._execute_thumbnail_action('/api/thumbnail/stop', t('thumbnail_task_stop'))

	def delete_thumbnail_tasks(self):
		reply = QMessageBox.question(
			self,
			t('thumbnail_task_delete_confirm_title'),
			t('thumbnail_task_delete_confirm_msg'),
			QMessageBox.Yes | QMessageBox.No,
			QMessageBox.No
		)
		if reply != QMessageBox.Yes:
			return
		self._execute_thumbnail_action('/api/thumbnail/delete', t('thumbnail_task_delete'), payload={'delete_files': True})

	def _apply_thumbnail_status(self, status: dict):
		"""将 API 状态应用到 UI"""
		if not isinstance(status, dict):
			return

		state = status.get('state', 'idle')
		message = self._thumbnail_state_to_text(state)
		raw_message = status.get('message') or ''
		total = int(status.get('total', 0) or 0)
		completed = int(status.get('completed', 0) or 0)
		failed = int(status.get('failed', 0) or 0)
		processing = int(status.get('processing', 0) or 0)
		queued = int(status.get('queued', 0) or 0)
		worker_count = int(status.get('worker_count', 0) or 0)

		done = completed + failed
		percent = int(done * 100 / total) if total > 0 else 0
		if state == 'completed' and total > 0:
			percent = 100
		self.thumbnail_task_progress.setValue(max(0, min(100, percent)))

		count_text = t(
			'thumbnail_task_count',
			done=done,
			total=total,
			queued=queued,
			processing=processing,
			failed=failed
		)
		self.thumbnail_task_count_label.setText(count_text)
		self.thumbnail_task_count_label.setStyleSheet("color: gray;")

		if not status.get('ffmpeg_available', True):
			ffmpeg_error = status.get('ffmpeg_error') or 'ffmpeg not found'
			message = t('thumbnail_task_ffmpeg_missing', error=ffmpeg_error)
			state = 'error'
		elif state == 'error' and raw_message:
			message = t('thumbnail_task_state_error') + f": {raw_message}"
		elif state in ('running', 'paused') and worker_count > 0:
			message = f"{message} (x{worker_count})"

		self._update_thumbnail_task_style(state, message)
		self._set_thumbnail_buttons_enabled(state, total)

	def _reset_thumbnail_panel(self):
		"""服务停止时隐藏缩略图面板"""
		self.thumbnail_task_group.setVisible(False)
		self.thumbnail_task_progress.setValue(0)
		self.thumbnail_task_count_label.setText(
			t('thumbnail_task_count', done=0, total=0, queued=0, processing=0, failed=0)
		)
		self._update_thumbnail_task_style('idle', t('thumbnail_task_state_idle'))
		self._set_thumbnail_buttons_enabled('idle', 0)

	def check_undownloaded_media(self):
		"""检测是否有未下载的媒体"""
		# 如果数据库中没有有效推文记录，不显示媒体检查控件
		if globals_module.db.count() == 0:
			self.media_check_group.setVisible(False)
			return

		# 如果已经有检测线程在运行，先停止它
		if self._media_check_thread and self._media_check_thread.isRunning():
			return

		# 显示检查中状态
		self._update_media_check_style('checking')
		self.media_check_group.setVisible(True)
		self.media_check_refresh_btn.setEnabled(False)

		media_path = load_config().get('download', 'base_path')

		# 启动检测线程
		self._media_check_thread = MediaDownloadCheckThread(globals_module.db, media_path, globals_module.ddb)
		self._media_check_thread.result.connect(self._on_media_check_result)
		self._media_check_thread.start()

	def _on_media_check_result(self, has_undownloaded: bool):
		"""媒体检测完成回调"""
		self.media_check_refresh_btn.setEnabled(True)
		if has_undownloaded:
			self._update_media_check_style('warning')
		else:
			self._update_media_check_style('success')

	def _update_media_check_style(self, state: str):
		"""更新媒体检查状态样式

		Args:
			state: 'checking' | 'warning' | 'success'
		"""
		self._media_check_state = state  # 保存当前状态
		if state == 'checking':
			self.media_check_indicator.setText("●")
			self.media_check_indicator.setStyleSheet("color: #666666; font-size: 16px;")  # 灰色
			self.media_check_label.setText(t('media_check_checking'))
			self.media_check_label.setStyleSheet("color: gray;")
		elif state == 'warning':
			self.media_check_indicator.setText("●")
			self.media_check_indicator.setStyleSheet("color: #EAB308; font-size: 16px;")  # 黄色
			self.media_check_label.setText(t('media_check_has_undownloaded'))
			self.media_check_label.setStyleSheet("color: #EAB308;")
		elif state == 'success':
			self.media_check_indicator.setText("●")
			self.media_check_indicator.setStyleSheet("color: #22C55E; font-size: 16px;")  # 绿色
			self.media_check_label.setText(t('media_check_all_downloaded'))
			self.media_check_label.setStyleSheet("color: #22C55E;")

	def open_profile_cache_dialog(self):
		"""打开头像缓存管理对话框"""
		dialog = ProfileImageCacheDialog(self)
		dialog.exec()

	def open_backup_settings_dialog(self):
		"""打开备份设置对话框"""
		dialog = BackupSettingsDialog(self)
		dialog.exec()

	def open_boot_task_dialog(self):
		"""打开开机自启设置"""
		dialog = BootTaskDialog(self)
		dialog.exec()

	def open_access_control_dialog(self):
		"""打开访问控制对话框"""
		whitelist_enabled, whitelist_ips, login_enabled, login_accounts = self.get_access_control_settings()
		dialog = AccessControlDialog(
			whitelist_enabled=whitelist_enabled,
			whitelist_ips=whitelist_ips,
			login_enabled=login_enabled,
			login_accounts=login_accounts,
			anonymous_role=load_anonymous_role(self.config),
			parent=self
		)
		if dialog.exec():
			(new_whitelist_enabled, new_whitelist_ips, new_login_enabled, new_login_accounts,
				new_anonymous_role) = dialog.get_settings()
			normalized_accounts = normalize_login_accounts(new_login_accounts)
			if new_login_enabled and not normalized_accounts:
				QMessageBox.warning(
					self,
					t('error'),
					t('access_login_no_accounts')
				)
				return
			self.save_access_control_settings(
				new_whitelist_enabled,
				new_whitelist_ips,
				new_login_enabled,
				normalized_accounts,
				new_anonymous_role
			)

	def open_database_viewer(self):
		# 使用局部变量而非实例属性，对话框关闭后可被正确回收
		db_viewer = DatabaseViewerDialog(
			on_media_changed=lambda: self.run_service_action(self.service.refresh_media_index)
		)
		db_viewer.exec()
		# 数据库记录窗口关闭后，如果服务正在运行，重新检测媒体状态
		if self.is_service_running():
			self.check_undownloaded_media()

	def on_auto_restore_changed(self, state):
		"""自动创建还原点状态改变时保存配置"""
		auto_restore = self.auto_restore_checkbox.isChecked()

		self.config = update_config({'restore_point': {'auto_create': auto_restore}})

	def get_default_restore_point_name(self) -> str:
		"""获取默认的还原点名称"""
		from datetime import datetime
		today = datetime.now()
		# 使用国际化的日期格式
		date_format = t('restore_point_date_format')
		date_str = today.strftime(date_format)
		# 获取今日已创建的还原点数量
		count = self.restore_point_manager.get_today_count()
		num = count + 1
		return t('restore_point_default_name', date=date_str, num=num)

	def create_restore_point(self, show_dialog: bool = True) -> bool:
		"""创建还原点
		
		Args:
			show_dialog: 是否显示输入对话框，False 时使用默认名称
		
		Returns:
			是否成功创建
		"""
		from PySide6.QtWidgets import QDialog
		default_name = self.get_default_restore_point_name()

		if show_dialog:
			dialog = RestorePointInputDialog(self, default_name)
			if dialog.exec() != QDialog.Accepted:
				return False
			name = dialog.get_name()
			if not name:
				name = default_name
		else:
			name = default_name

		# 创建还原点
		success, result = self.restore_point_manager.create_restore_point(
			name,
			globals_module.main_db_path,
			globals_module.deleted_db_path,
			auto=not show_dialog
		)

		if success:
			if show_dialog:
				QMessageBox.information(
					self,
					t('restore_point_success'),
					t('restore_point_success_msg', name=name)
				)
			return True
		else:
			QMessageBox.warning(
				self,
				t('error'),
				t('restore_point_failed', error=result)
			)
			return False

	def restore_from_point(self):
		"""从还原点还原"""
		# 还原会替换数据库文件，必须先停止后台服务
		if self._service_state != STOPPED:
			QMessageBox.warning(
				self,
				t('error'),
				t('web_server_status_on') + '\n\n' + t('restore_point_stop_server_first')
			)
			return

		from PySide6.QtWidgets import QDialog
		dialog = RestorePointListDialog(self)
		if dialog.exec() != QDialog.Accepted:
			return

		point = dialog.get_selected_point()
		if not point:
			return

		# 列表打开期间服务可能已经起来了（比如开机任务）。拿住服务的锁，还原期间它也启动不了
		service_lock = FileLock(lock_file_path())
		if not service_lock.acquire():
			QMessageBox.warning(
				self,
				t('error'),
				t('web_server_status_on') + '\n\n' + t('restore_point_stop_server_first')
			)
			return
		try:
			success, result = self.restore_point_manager.restore_from_point(
				point["folder_path"],
				globals_module.main_db_path,
				globals_module.deleted_db_path,
				globals_module.db,
				globals_module.ddb
			)
		finally:
			service_lock.release()

		if success:
			# 重新打开数据库
			from database import TweetDatabase
			globals_module.db = TweetDatabase(globals_module.main_db_path)
			globals_module.ddb = TweetDatabase(globals_module.deleted_db_path)

			QMessageBox.information(
				self,
				t('restore_point_restore_success'),
				t('restore_point_restore_success_msg', name=result)
			)
		else:
			# 还原失败时也需要重新打开数据库
			from database import TweetDatabase
			globals_module.db = TweetDatabase(globals_module.main_db_path)
			globals_module.ddb = TweetDatabase(globals_module.deleted_db_path)

			QMessageBox.warning(
				self,
				t('error'),
				t('restore_point_restore_failed', error=result)
			)

	def auto_create_restore_point_if_needed(self) -> bool:
		"""如果需要，自动创建还原点
		
		Returns:
			是否成功（如果不需要创建也返回 True）
		"""
		if self.auto_restore_checkbox.isChecked():
			return self.create_restore_point(show_dialog=False)
		return True
