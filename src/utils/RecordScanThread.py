# -*- coding: utf-8 -*-
import logging

from PySide6.QtCore import QThread, Signal

from services.record_scan import scan_records

logger = logging.getLogger(__name__)


class RecordScanThread(QThread):
	"""在后台扫描数据库和媒体目录，窗口在此期间保持可操作"""
	scanned = Signal(object)  # ScanResult
	failed = Signal(str)

	def __init__(self, db, media_path: str, parent=None):
		super().__init__(parent)
		self.db = db
		self.media_path = media_path

	def run(self):
		try:
			result = scan_records(self.db, self.media_path, self.isInterruptionRequested)
		except Exception as e:
			logger.exception('扫描数据库记录失败')
			self.failed.emit(str(e))
			return
		if result is not None:
			self.scanned.emit(result)
