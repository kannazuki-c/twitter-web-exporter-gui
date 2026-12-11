# -*- coding: utf-8 -*-
"""桌面窗口和后台服务之间的通信都放在线程里，服务响应慢时窗口不受影响"""
import logging

from PySide6.QtCore import QThread, Signal

from app_signal import SignalListener

logger = logging.getLogger(__name__)

_POLL_INTERVAL_MS = 1500


class ServiceMonitorThread(QThread):
	"""定时查询服务状态"""
	updated = Signal(dict)

	def __init__(self, client, parent=None):
		super().__init__(parent)
		self.client = client

	def run(self):
		while not self.isInterruptionRequested():
			try:
				self.updated.emit(self.client.probe())
			except Exception:
				logger.exception('查询后台服务状态失败')
			# 分段等待，退出时不用等满一个周期
			for _ in range(_POLL_INTERVAL_MS // 100):
				if self.isInterruptionRequested():
					return
				self.msleep(100)


class SignalWatcherThread(QThread):
	"""等待其他进程发来的通知"""
	fired = Signal(str)

	def __init__(self, kinds, parent=None):
		super().__init__(parent)
		self.kinds = kinds

	def run(self):
		listener = SignalListener(self.kinds)
		try:
			while not self.isInterruptionRequested():
				kind = listener.wait(300)
				if kind:
					self.fired.emit(kind)
		finally:
			listener.close()


class ServiceActionThread(QThread):
	"""执行一次启动、停止这类可能要等待的操作"""
	completed = Signal(bool, str)

	def __init__(self, action, parent=None):
		super().__init__(parent)
		self.action = action

	def run(self):
		try:
			ok, detail = self.action()
		except Exception as e:
			logger.exception('后台服务操作失败')
			ok, detail = False, str(e)
		if isinstance(detail, dict):
			detail = detail.get('error', '')
		self.completed.emit(bool(ok), str(detail or ''))
