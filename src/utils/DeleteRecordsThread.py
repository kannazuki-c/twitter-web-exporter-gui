# -*- coding: utf-8 -*-
# @Author: 神无月可乐
# @Create at: 2025/12/13 01:04
import logging

from PySide6.QtCore import QThread, Signal

logger = logging.getLogger(__name__)


class DeleteRecordsThread(QThread):
	done = Signal(int)  # 删除的记录数量
	failed = Signal(str)

	def __init__(self, doc_ids, db):
		super().__init__()
		self.doc_ids = doc_ids
		self.db = db

	def run(self):
		try:
			self.done.emit(self.db.remove(doc_ids=self.doc_ids))
		except Exception as e:
			logger.exception('删除记录失败')
			self.failed.emit(str(e))
