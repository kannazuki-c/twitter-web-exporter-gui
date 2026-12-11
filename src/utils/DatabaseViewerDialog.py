# -*- coding: utf-8 -*-
# @Author: 神无月可乐
# @Create at: 2025/12/13 01:03
import json

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QGuiApplication, QKeySequence
from PySide6.QtWidgets import QAbstractItemView, QCheckBox, QDialog, QHeaderView, QLabel, QMenu, QPushButton, \
	QHBoxLayout, QLineEdit, QProgressBar, QTableView, QVBoxLayout, QMessageBox, QTextEdit

from app_config import load_config, update_config
from downloader import DownloadWindow
from i18n import t

import src.utils.globals as globals_module
from src.utils.DeleteConfirmationDialog import DeleteConfirmationDialog
from src.utils.DeleteRecordsThread import DeleteRecordsThread
from src.utils.MoveRecordsThread import MoveRecordsThread
from src.utils.RecordScanThread import RecordScanThread
from src.utils.RecordsTableModel import COLUMN_TEXT, RecordsTableModel, one_line
from src.utils.SyncProgressDialog import SyncProgressDialog

_ROW_HEIGHT = 26
_FILTER_DELAY_MS = 200


class DatabaseViewerDialog(QDialog):
	def __init__(self, on_media_changed=None):
		"""
		:param on_media_changed: 下载了新文件后调用
		"""
		super().__init__()
		self.on_media_changed = on_media_changed
		self.scan_result = None
		self.progress_dialog = None
		self.worker = None  # 正在运行的删除/移动线程
		self.download_occurred = False
		self._scan_thread = None
		self._reload_pending = False
		self.setWindowTitle(t('database_records'))
		# 设置关闭时自动销毁，防止内存泄漏
		self.setAttribute(Qt.WA_DeleteOnClose, True)
		self.resize(1000, 560)

		# 添加提示标签
		self.info_label = QLabel(t('table_hint'))
		self.info_label.setAlignment(Qt.AlignCenter)

		# 添加提示标签
		self.info_label2 = QLabel("")
		self.info_label2.setAlignment(Qt.AlignCenter)

		# 加载中只显示一条进度，窗口仍然可以移动、关闭
		self.loading_bar = QProgressBar()
		self.loading_bar.setRange(0, 0)
		self.loading_bar.setTextVisible(False)
		self.loading_bar.setFixedHeight(6)
		self.loading_bar.setVisible(False)

		# 过滤
		self.filter_input = QLineEdit()
		self.filter_input.setPlaceholderText(t('records_filter_placeholder'))
		self.filter_input.setClearButtonEnabled(True)
		self.only_missing_checkbox = QCheckBox(t('records_only_missing'))
		self._filter_timer = QTimer(self)
		self._filter_timer.setSingleShot(True)
		self._filter_timer.setInterval(_FILTER_DELAY_MS)
		self._filter_timer.timeout.connect(self.apply_filter)
		self.filter_input.textChanged.connect(self._filter_timer.start)
		self.only_missing_checkbox.stateChanged.connect(self.apply_filter)
		filter_layout = QHBoxLayout()
		filter_layout.addWidget(self.filter_input)
		filter_layout.addWidget(self.only_missing_checkbox)

		# 设置表格
		self.model = RecordsTableModel(self)
		self.table = QTableView()
		self.table.setModel(self.model)
		self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
		self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
		self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
		self.table.setWordWrap(False)
		self.table.setContextMenuPolicy(Qt.CustomContextMenu)
		self.table.customContextMenuRequested.connect(self.show_context_menu)
		self.table.doubleClicked.connect(lambda index: self.view_record(self.model.row_at(index.row())))
		# 固定行高：视图不需要逐行测量，行数多时滚动也不受影响
		self.table.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
		self.table.verticalHeader().setDefaultSectionSize(_ROW_HEIGHT)
		self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
		for column, width in enumerate((145, 165, 250, 100, 60, 100, 140)):
			self.table.setColumnWidth(column, width)

		copy_action = QAction(self.table)
		copy_action.setShortcut(QKeySequence.Copy)
		copy_action.triggered.connect(self.copy_current_cell)
		self.table.addAction(copy_action)

		# 创建按钮
		self.refresh_btn = QPushButton(t('refresh'))
		self.view_btn = QPushButton(t('view'))
		self.delete_selected_btn = QPushButton(t('records_delete_selected'))
		self.check_image_urls_btn = QPushButton(t('check_undownloaded_images'))
		self.check_video_urls_btn = QPushButton(t('check_undownloaded_videos'))
		self.delete_outdated_record_btn = QPushButton(t('delete_outdated_records'))

		# 连接按钮点击事件
		self.refresh_btn.clicked.connect(self.refresh_table)
		self.view_btn.clicked.connect(self.view_selected)
		self.delete_selected_btn.clicked.connect(self.delete_selected)
		self.check_image_urls_btn.clicked.connect(self.check_image_urls)
		self.check_video_urls_btn.clicked.connect(self.check_video_urls)
		self.delete_outdated_record_btn.clicked.connect(self.delete_outdated_record)

		# 按钮水平布局
		buttons_layout = QHBoxLayout()
		buttons_layout.addWidget(self.refresh_btn)
		buttons_layout.addWidget(self.view_btn)
		buttons_layout.addWidget(self.delete_selected_btn)
		buttons_layout.addWidget(self.check_image_urls_btn)
		buttons_layout.addWidget(self.check_video_urls_btn)
		buttons_layout.addWidget(self.delete_outdated_record_btn)

		# 加载配置
		self.config = load_config()
		self.base_path = self.config.get('download', 'base_path')

		path_layout = QHBoxLayout()
		path_label = QLabel(t('media_scan_path'))
		self.path_input = QLineEdit(self.base_path)
		# 输入完成后才保存并重新扫描，而不是每敲一个字符一次
		self.path_input.editingFinished.connect(self.on_path_changed)
		path_layout.addWidget(path_label)
		path_layout.addWidget(self.path_input)

		# 主布局
		layout = QVBoxLayout()
		layout.addLayout(filter_layout)
		layout.addWidget(self.loading_bar)
		layout.addWidget(self.table)
		layout.addLayout(path_layout)
		layout.addLayout(buttons_layout)  # 添加按钮布局
		layout.addWidget(self.info_label)
		layout.addWidget(self.info_label2)
		self.setLayout(layout)

		self.refresh_table()

	def on_path_changed(self):
		"""路径改变时保存到配置"""
		text = self.path_input.text()
		if text == self.base_path:
			return
		self.base_path = text
		self.config = update_config({'download': {'base_path': text}})
		self.refresh_table()

	def apply_filter(self):
		self.model.set_filter(self.filter_input.text(), self.only_missing_checkbox.isChecked())

	# ---- 加载 ----

	def refresh_table(self):
		"""在后台重新扫描；正在扫描时等它结束后再来一次"""
		if self._scan_thread is not None:
			self._reload_pending = True
			return
		self._set_busy(True)
		self.info_label2.setText(t('loading_data'))
		self._scan_thread = RecordScanThread(globals_module.db, self.path_input.text())
		self._scan_thread.scanned.connect(self.on_scanned)
		self._scan_thread.failed.connect(self.on_scan_failed)
		self._scan_thread.finished.connect(self.on_scan_thread_finished)
		self._scan_thread.start()

	def on_scanned(self, result):
		self.scan_result = result
		self.model.set_rows(result.rows)

		text = t('archived_stats', tweets=len(result.rows), photos=result.photo_total, videos=result.video_total)
		count = len(result.missing_rows)
		text += t('all_downloaded') if count == 0 else t('tweets_need_download', count=count)
		self.info_label2.setText(text)

	def on_scan_failed(self, error):
		self.info_label2.setText(t('records_load_failed', error=error))

	def on_scan_thread_finished(self):
		thread = self._scan_thread
		self._scan_thread = None
		if thread is not None:
			thread.deleteLater()
		self._set_busy(False)
		if self._reload_pending:
			self._reload_pending = False
			self.refresh_table()

	def _set_busy(self, busy: bool):
		self.loading_bar.setVisible(busy)
		self._update_buttons()

	def _update_buttons(self):
		enabled = self._scan_thread is None and self.worker is None
		for button in (self.check_image_urls_btn, self.check_video_urls_btn, self.delete_outdated_record_btn,
				self.delete_selected_btn):
			button.setEnabled(enabled)

	# ---- 单条记录 ----

	def selected_rows(self):
		return [self.model.row_at(index.row()) for index in self.table.selectionModel().selectedRows()]

	def show_context_menu(self, position):
		index = self.table.indexAt(position)
		if not index.isValid():
			return
		# 菜单打开期间扫描可能结束、模型会重置，这里先取出这一行，不能保留 index
		row = self.model.row_at(index.row())
		column = index.column()
		menu = QMenu(self)
		menu.addAction(t('view'), lambda: self.view_record(row))
		menu.addAction(t('records_copy_cell'), lambda: self.copy_cell(row, column))
		menu.addSeparator()
		delete_action = menu.addAction(t('records_delete_selected'), self.delete_selected)
		delete_action.setEnabled(self.delete_selected_btn.isEnabled())
		menu.exec(self.table.viewport().mapToGlobal(position))

	def copy_cell(self, row, column):
		text = row.full_text if column == COLUMN_TEXT else self.model.cell_text(row, column)
		QGuiApplication.clipboard().setText(text)

	def copy_current_cell(self):
		index = self.table.currentIndex()
		if index.isValid():
			self.copy_cell(self.model.row_at(index.row()), index.column())

	def view_selected(self):
		index = self.table.currentIndex()
		if index.isValid():
			self.view_record(self.model.row_at(index.row()))

	def view_record(self, row):
		# 完整记录只在查看时读取
		record = globals_module.db.get_by_doc_id(row.doc_id)
		if record is None:
			QMessageBox.information(self, t('hint'), t('records_gone'))
			return
		self.view_text(t('view_record'), json.dumps(record, indent=4, ensure_ascii=False))

	def view_text(self, title, text):
		# 查看记录的窗口，使用局部变量，设置自动销毁
		dialog = QDialog(self)
		dialog.setAttribute(Qt.WA_DeleteOnClose, True)
		dialog.setWindowTitle(title)
		dialog.resize(500, 400)

		text_edit = QTextEdit()
		text_edit.setReadOnly(True)
		text_edit.setPlainText(text)

		layout = QVBoxLayout()
		layout.addWidget(text_edit)
		dialog.setLayout(layout)
		dialog.exec()

	def delete_selected(self):
		rows = self.selected_rows()
		if not rows:
			return
		reply = QMessageBox.question(
			self, t('delete_confirm_title'), t('records_delete_selected_msg', count=len(rows)),
			QMessageBox.Yes | QMessageBox.No, QMessageBox.No
		)
		if reply == QMessageBox.Yes:
			self.start_delete_records([row.doc_id for row in rows])

	# ---- 批量处理失效记录 ----

	def delete_outdated_record(self):
		# 创建一个消息框
		msg_box = QMessageBox(self)
		msg_box.setIcon(QMessageBox.Warning)
		msg_box.setWindowTitle(t('delete_records_title'))
		msg_box.setText(t('delete_records_msg'))

		# 添加按钮
		delete_button = msg_box.addButton(t('permanently_delete'), QMessageBox.AcceptRole)
		move_button = msg_box.addButton(t('move_to_deleted'), QMessageBox.ActionRole)
		cancel_button = msg_box.addButton(t('cancel'), QMessageBox.RejectRole)

		# 设置取消按钮为默认按钮
		msg_box.setDefaultButton(cancel_button)

		# 显示对话框并等待用户选择
		msg_box.exec()

		# 根据用户的选择执行相应的操作
		if msg_box.clickedButton() == delete_button:
			self.secondary_operation_confirmation("del")
		elif msg_box.clickedButton() == move_button:
			self.secondary_operation_confirmation("mov")

	def secondary_operation_confirmation(self, operation_type):
		operation_type_text = t('operation_delete') if operation_type == "del" else t('operation_move')

		# 收集需要删除的记录
		rows = self.scan_result.missing_rows if self.scan_result else []
		if not rows:
			QMessageBox.information(self, t('hint'), t('no_records_to_operate', operation=operation_type_text))
			return

		# 目录里一个媒体文件都没有时，全部记录都会被判定为失效：多半是路径错了或磁盘没挂上
		if self.scan_result.media_file_count == 0:
			QMessageBox.warning(self, t('error'), t('records_no_media_files', path=self.path_input.text()))
			return

		# 显示确认窗口
		confirmation_dialog = DeleteConfirmationDialog([one_line(row.full_text) for row in rows], operation_type_text)
		if confirmation_dialog.exec() == QDialog.Accepted:
			# 用户确认删除
			doc_ids = [row.doc_id for row in rows]
			if operation_type == "del":
				self.start_delete_records(doc_ids)
			elif operation_type == "mov":
				self.start_move_records(doc_ids)

	def start_delete_records(self, doc_ids):
		self._start_worker(DeleteRecordsThread(doc_ids, globals_module.db), 'records_deleted')

	def start_move_records(self, doc_ids):
		# 从配置读取反转插入设置
		config = load_config()
		reverse_insert = config.getboolean('general', 'reverse_insert', fallback=True)
		self._start_worker(
			MoveRecordsThread(doc_ids, globals_module.db, globals_module.ddb, reverse_insert=reverse_insert),
			'records_moved'
		)

	def _start_worker(self, worker, message_key):
		if self.worker is not None:
			return
		self.progress_dialog = SyncProgressDialog(self)
		self.progress_dialog.show()
		self.worker = worker
		self._update_buttons()
		worker.done.connect(lambda count: self._on_worker_done(t(message_key, count=count)))
		worker.failed.connect(self._on_worker_failed)
		worker.start()

	def _finish_worker(self):
		self.progress_dialog.close()
		worker = self.worker
		self.worker = None
		worker.wait()
		worker.deleteLater()
		self._update_buttons()

	def _on_worker_done(self, message):
		self._finish_worker()
		QMessageBox.information(self, t('operation_complete'), message)
		self.refresh_table()

	def _on_worker_failed(self, error):
		self._finish_worker()
		QMessageBox.warning(self, t('error'), error)
		self.refresh_table()

	# ---- 下载 ----

	def missing_tasks(self, kind):
		"""kind: 'photos' 或 'videos'"""
		if not self.scan_result:
			return []
		attribute = 'missing_photos' if kind == 'photos' else 'missing_videos'
		return [task for row in self.scan_result.rows for task in getattr(row, attribute)]

	def check_image_urls(self):
		urls = [task['url'] for task in self.missing_tasks('photos')]
		self._show_missing_dialog(t('undownloaded_images_title', count=len(urls)), urls, [
			(t('download_all'), lambda: self.download_missing('photos')),
			(t('download_first_50'), lambda: self.download_missing('photos', 50)),
		])

	def check_video_urls(self):
		urls = [task['url'] for task in self.missing_tasks('videos')]
		self._show_missing_dialog(t('undownloaded_videos_title', count=len(urls)), urls, [
			(t('download'), lambda: self.download_missing('videos')),
		])

	def _show_missing_dialog(self, title, urls, buttons):
		# 标记是否进行了下载
		self.download_occurred = False

		# 使用局部变量，设置自动销毁
		dialog = QDialog(self)
		dialog.setAttribute(Qt.WA_DeleteOnClose, True)
		dialog.setWindowTitle(title)
		dialog.resize(400, 300)

		text_edit = QTextEdit()
		text_edit.setReadOnly(True)
		text_edit.setPlainText("\n".join(urls))

		layout = QVBoxLayout()
		layout.addWidget(text_edit)

		for text, handler in buttons:
			btn = QPushButton(text)
			btn.setAutoDefault(False)
			btn.setEnabled(bool(urls))
			btn.clicked.connect(handler)
			layout.addWidget(btn)

		dialog.setLayout(layout)
		dialog.exec()

		# dialog关闭后，如果进行了下载才刷新主窗口
		if self.download_occurred:
			self.refresh_table()

	def download_missing(self, kind, batch_size=-1):
		tasks = self.missing_tasks(kind)
		if batch_size != -1:
			tasks = tasks[:batch_size]
		download_window = DownloadWindow(tasks, base_path=self.base_path, parent=self)
		download_window.exec()
		if download_window.download_started:
			self.download_occurred = True
			if self.on_media_changed:
				self.on_media_changed()

	def _release_threads(self):
		"""等后台线程退出：线程对象比窗口活得久时，整个程序会崩溃"""
		self._filter_timer.stop()
		self._reload_pending = False
		thread = self._scan_thread
		if thread is not None:
			thread.requestInterruption()
			thread.wait()
		self.model.clear()
		self.scan_result = None

	def reject(self):
		"""Esc 走这里，不经过 closeEvent"""
		if self.worker is not None:
			return
		self._release_threads()
		super().reject()

	def closeEvent(self, event):
		# 删除和移动进行中不能关闭，等它做完
		if self.worker is not None:
			event.ignore()
			return
		self._release_threads()
		event.accept()
