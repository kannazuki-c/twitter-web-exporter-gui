# -*- coding: utf-8 -*-
# @Author: 神无月可乐
# @Create at: 2025/12/13 01:04
import logging

from PySide6.QtCore import QThread, Signal

logger = logging.getLogger(__name__)

# 完整记录比较大，分批读取和写入，避免一次占用太多内存
_BATCH_SIZE = 200


class MoveRecordsThread(QThread):
	done = Signal(int)  # 移动的记录数量
	failed = Signal(str)

	def __init__(self, doc_ids, main_db, deleted_db, reverse_insert=True):
		"""
		:param doc_ids: 要移动的记录，最新在前
		:param reverse_insert: 与导入时相同的含义：True 时按给定顺序写入删除库，否则反过来
		"""
		super().__init__()
		self.doc_ids = doc_ids
		self.main_db = main_db
		self.deleted_db = deleted_db
		self.reverse_insert = reverse_insert

	def run(self):
		try:
			ordered = list(self.doc_ids) if self.reverse_insert else list(self.doc_ids)[::-1]
			moved = 0
			# 每批先写入删除库再从主库删除，中途失败时已处理的批次不会丢也不会重复
			for start in range(0, len(ordered), _BATCH_SIZE):
				batch = ordered[start:start + _BATCH_SIZE]
				records = self.main_db.get_by_doc_ids(batch)
				self.deleted_db.insert_multiple([
					{k: v for k, v in record.items() if not k.startswith('_') and k != 'doc_id'}
					for record in records
				])
				# 只删除确认已在删除库里的：异常数据被跳过时要留在主库，不能丢
				confirmed = [record['doc_id'] for record in records if self.deleted_db.exists(record['id'])]
				self.main_db.remove(doc_ids=confirmed)
				moved += len(confirmed)
			self.done.emit(moved)
		except Exception as e:
			logger.exception('移动记录失败')
			self.failed.emit(str(e))
