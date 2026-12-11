# -*- coding: utf-8 -*-
# @Author: 神无月可乐
# @Create at: 2025/12/13 01:04
import logging

from PySide6.QtCore import QThread, Signal

from tweet_utils import build_media_index, is_downloaded_file

logger = logging.getLogger(__name__)


class MediaDownloadCheckThread(QThread):
	"""检测是否有未下载的媒体（判定规则与 Web 端一致）"""
	# 信号：has_undownloaded (是否有未下载的媒体)
	result = Signal(bool)

	def __init__(self, database, media_path: str, deleted_database=None):
		super().__init__()
		self.database = database
		self.media_path = media_path
		self.deleted_database = deleted_database

	def run(self):
		try:
			index = build_media_index(self.media_path)
			for row in self.database.iter_media(exclude_db=self.deleted_database):
				if not is_downloaded_file(index.get(row['media_id'], ''), row['type']):
					self.result.emit(True)
					return
			self.result.emit(False)
		except Exception:
			logger.exception('检测未下载媒体时出错')
			self.result.emit(False)
