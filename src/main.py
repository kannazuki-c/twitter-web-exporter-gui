import logging
import os
import sys

# 将项目根目录添加到 Python 路径，支持 src.xxx 的导入方式
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from log_setup import setup_logging

SERVICE_FLAG = '--service'
TRAY_FLAG = '--tray'
QUIT_FLAG = '--quit'
WORKDIR_FLAG = '--workdir'


def apply_workdir():
	"""登录时自动启动的程序工作目录不确定，而配置和数据都按工作目录找"""
	if WORKDIR_FLAG in sys.argv:
		index = sys.argv.index(WORKDIR_FLAG)
		if index + 1 < len(sys.argv):
			os.chdir(sys.argv[index + 1])


def run_service() -> int:
	"""后台服务：这条路径上不能导入 Qt"""
	setup_logging('twegui-service.log')
	from service_host import run_service as serve
	return serve()


def run_tray() -> int:
	setup_logging('twegui-tray.log')
	from tray_app import run_tray as tray
	return tray()


def run_quit() -> int:
	"""结束这个目录下的托盘、窗口和服务，用于替换程序前"""
	setup_logging('twegui-tray.log')
	from app_signal import TRAY_QUIT, send_signal
	from file_lock import FileLock
	from service_client import ServiceClient, shutdown_everything, tray_lock_path, wait_until_released

	if FileLock(tray_lock_path()).is_held_elsewhere():
		send_signal(TRAY_QUIT)
		return 0 if wait_until_released(tray_lock_path(), 45) else 1
	ok, _error = shutdown_everything(ServiceClient())
	return 0 if ok else 1


def wait_for_service_startup():
	"""服务正在升级数据库时等它完成，否则窗口打开数据库要长时间卡住而没有任何提示"""
	from PySide6.QtCore import QEventLoop, QTimer, Qt
	from PySide6.QtWidgets import QProgressDialog

	from i18n import t
	from service_client import STARTING, ServiceClient

	client = ServiceClient()
	if client.probe()['state'] != STARTING:
		return

	dialog = QProgressDialog(t('service_wait_startup'), t('cancel'), 0, 0)
	dialog.setWindowTitle(t('please_wait_title'))
	dialog.setWindowModality(Qt.ApplicationModal)
	dialog.setMinimumDuration(0)
	dialog.show()
	while client.probe()['state'] == STARTING:
		if dialog.wasCanceled():
			sys.exit(0)
		loop = QEventLoop()
		QTimer.singleShot(300, loop.quit)
		loop.exec()
	dialog.close()


def run_gui() -> int:
	setup_logging()

	from app_signal import CONSOLE_QUIT, CONSOLE_SHOW, send_signal
	from file_lock import FileLock
	from service_client import console_lock_path, spawn_self, tray_lock_path

	# 窗口只开一个：已经开着时让它显示出来
	console_lock = FileLock(console_lock_path())
	if not console_lock.acquire():
		send_signal(CONSOLE_SHOW)
		return 0

	# 打开过窗口之后托盘就一直在，服务的状态随时看得到
	if not FileLock(tray_lock_path()).is_held_elsewhere():
		spawn_self(TRAY_FLAG)

	from PySide6.QtGui import QIcon, QFont
	from PySide6.QtWidgets import QApplication

	from app_config import load_config
	from i18n import set_language

	# 全局配置
	config = load_config()

	# 初始化语言设置
	set_language(config.get('general', 'language'))

	app = QApplication(sys.argv)
	app.setFont(QFont("Cascadia Mono, Microsoft YaHei", 8))

	# 从文件路径加载图标（兼容开发环境和 PyInstaller 打包后环境）
	if getattr(sys, 'frozen', False):
		# PyInstaller 打包后的环境，资源在 _MEIPASS 目录下
		base_path = sys._MEIPASS
	else:
		# 开发环境，获取项目根目录
		base_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

	ico_path = os.path.join(base_path, 'app.ico')
	if os.path.exists(ico_path):
		app_icon = QIcon(ico_path)
		app.setWindowIcon(app_icon)  # 设置为全局图标

	wait_for_service_startup()

	# 这一步会打开数据库，放在等待之后
	from src.utils.MainWindow import MainWindow

	from src.utils.ServiceThreads import SignalWatcherThread

	window = MainWindow()
	window.show()

	def on_signal(kind):
		if kind == CONSOLE_QUIT:
			app.closeAllWindows()
		elif kind == CONSOLE_SHOW:
			window.showNormal()
			window.raise_()
			window.activateWindow()

	watcher = SignalWatcherThread([CONSOLE_SHOW, CONSOLE_QUIT])
	watcher.fired.connect(on_signal)
	watcher.start()

	code = app.exec()
	watcher.requestInterruption()
	watcher.wait(3000)
	console_lock.release()
	return code


if __name__ == "__main__":
	apply_workdir()
	if SERVICE_FLAG in sys.argv:
		code = run_service()
		logging.shutdown()
		# 第三方库留下的非守护线程不能阻止服务退出
		os._exit(code)
	if QUIT_FLAG in sys.argv:
		sys.exit(run_quit())
	if TRAY_FLAG in sys.argv:
		sys.exit(run_tray())
	sys.exit(run_gui())
