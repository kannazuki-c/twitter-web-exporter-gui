# -*- coding: utf-8 -*-
"""
托盘图标（twegui.exe --tray）：显示后台服务状态，提供一键退出

独立的轻量进程：不打开数据库，也不加载窗口的代码。图标颜色表示服务状态，所以托盘在但服务
停了也看得出来。退出会同时结束服务和控制台窗口，这样程序文件就都释放了。
"""

import logging
import os
import sys
import webbrowser

from PySide6.QtCore import QObject, QRectF, Qt
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from app_config import load_config
from app_signal import TRAY_QUIT
from file_lock import FileLock
from i18n import set_language, t
from service_client import RUNNING, STARTING, STOPPED, ServiceClient, shutdown_everything, spawn_self, tray_lock_path
from src.utils.ServiceThreads import ServiceActionThread, ServiceMonitorThread, SignalWatcherThread
from version import APP_DISPLAY_NAME

logger = logging.getLogger(__name__)

STATE_COLORS = {
    RUNNING: '#22C55E',
    STARTING: '#EAB308',
    STOPPED: '#EF4444',
}

_ICON_SIZE = 64


def app_icon() -> QIcon:
    if getattr(sys, 'frozen', False):
        base_path = sys._MEIPASS
    else:
        base_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return QIcon(os.path.join(base_path, 'app.ico'))


def status_icon(base: QIcon, state: str) -> QIcon:
    """程序图标右下角叠一个状态圆点"""
    pixmap = QPixmap(_ICON_SIZE, _ICON_SIZE)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    base.paint(painter, 0, 0, _ICON_SIZE, _ICON_SIZE)
    diameter = _ICON_SIZE * 0.5
    offset = _ICON_SIZE - diameter - 2
    painter.setPen(QPen(QColor('white'), 4))
    painter.setBrush(QColor(STATE_COLORS[state]))
    painter.drawEllipse(QRectF(offset, offset, diameter, diameter))
    painter.end()
    return QIcon(pixmap)


class TrayController(QObject):
    def __init__(self, client, base_icon: QIcon, quit_app):
        super().__init__()
        self.client = client
        self.quit_app = quit_app
        self.state = None
        self.status = {}
        self.busy = False
        self.exiting = False
        self._stopping_on_purpose = False
        self._threads = set()
        self._icons = {state: status_icon(base_icon, state) for state in STATE_COLORS}

        self.tray = QSystemTrayIcon(self._icons[STOPPED])
        self.tray.activated.connect(self.on_activated)

        self.menu = QMenu()
        self.status_action = QAction(self.menu)
        self.status_action.setEnabled(False)
        self.open_console_action = QAction(t('tray_open_console'), self.menu)
        self.open_console_action.triggered.connect(self.open_console)
        self.open_web_action = QAction(t('tray_open_web'), self.menu)
        self.open_web_action.triggered.connect(self.open_web)
        self.start_action = QAction(self.menu)
        self.start_action.triggered.connect(self.start_or_restart)
        self.stop_action = QAction(t('tray_stop_service'), self.menu)
        self.stop_action.triggered.connect(self.stop_service)
        self.exit_action = QAction(t('tray_exit'), self.menu)
        self.exit_action.triggered.connect(self.exit_with_confirmation)

        self.menu.addAction(self.status_action)
        self.menu.addSeparator()
        self.menu.addAction(self.open_console_action)
        self.menu.addAction(self.open_web_action)
        self.menu.addSeparator()
        self.menu.addAction(self.start_action)
        self.menu.addAction(self.stop_action)
        self.menu.addSeparator()
        self.menu.addAction(self.exit_action)
        self.tray.setContextMenu(self.menu)

        self.on_service_update({'state': STOPPED, 'status': {}, 'error': ''})
        self.state = None
        self.tray.show()

    # ---- 状态 ----

    def on_service_update(self, update: dict):
        previous = self.state
        state = update['state']
        self.state = state
        # 一时没响应时保留上一次的详情，停止前的任务确认要用到
        if not update.get('stale'):
            self.status = update.get('status') or {}

        self.tray.setIcon(self._icons[state])
        text = self.status_text()
        self.tray.setToolTip(f'{APP_DISPLAY_NAME}\n{text}')
        self.status_action.setText(text)
        self._update_actions()

        if previous == RUNNING and state == STOPPED and not self._stopping_on_purpose:
            self.tray.showMessage(APP_DISPLAY_NAME, t('tray_service_stopped_notice'), QSystemTrayIcon.Warning)
        if state == STOPPED:
            self._stopping_on_purpose = False

    def status_text(self) -> str:
        if self.state == RUNNING:
            memory = self.status.get('memory_mb')
            text = t('web_server_status_on')
            return f'{text} · {memory} MB' if memory else text
        if self.state == STARTING:
            return t('web_server_starting')
        return t('web_server_status_off')

    def _update_actions(self):
        idle = not self.busy and not self.exiting
        running = self.state == RUNNING
        self.open_web_action.setEnabled(running and bool(self.status.get('url')))
        self.start_action.setText(t('tray_restart_service') if running else t('tray_start_service'))
        self.start_action.setEnabled(idle and self.state in (RUNNING, STOPPED))
        self.stop_action.setEnabled(idle and self.state in (RUNNING, STARTING))
        self.exit_action.setEnabled(not self.exiting)

    # ---- 操作 ----

    def on_activated(self, reason):
        if reason == QSystemTrayIcon.DoubleClick:
            self.open_console()

    def open_console(self):
        # 窗口已经打开时，新进程会让它显示出来然后自己退出
        spawn_self()

    def open_web(self):
        url = self.status.get('url')
        if url:
            webbrowser.open(url)

    def confirm_interrupting_jobs(self) -> bool:
        jobs = self.status.get('active_jobs') or []
        if not jobs:
            return True
        reply = QMessageBox.question(
            None, t('service_stop_confirm_title'),
            t('service_stop_confirm_msg', jobs=', '.join(t(f'service_job_{job}') for job in jobs)),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        return reply == QMessageBox.Yes

    def run_action(self, action, on_completed):
        self.busy = True
        self._update_actions()
        thread = ServiceActionThread(action)
        self._threads.add(thread)
        thread.completed.connect(on_completed)
        thread.finished.connect(lambda: self._threads.discard(thread))
        thread.finished.connect(thread.deleteLater)
        thread.start()

    def _on_action_done(self, ok: bool, error: str):
        self.busy = False
        self._update_actions()
        if not ok:
            self._stopping_on_purpose = False
            QMessageBox.warning(None, t('error'), t('web_server_error', error=error))

    def start_or_restart(self):
        if self.state == RUNNING:
            if self.confirm_interrupting_jobs():
                self._stopping_on_purpose = True
                self.run_action(self.client.restart, self._on_action_done)
        else:
            self.run_action(self.client.start, self._on_action_done)

    def stop_service(self):
        if self.confirm_interrupting_jobs():
            self._stopping_on_purpose = True
            self.run_action(self.client.stop, self._on_action_done)

    def exit_with_confirmation(self):
        if self.confirm_interrupting_jobs():
            self.exit_now()

    def exit_now(self):
        """停止服务、关闭控制台窗口，然后退出托盘"""
        if self.exiting:
            return
        self.exiting = True
        self._stopping_on_purpose = True
        self.tray.setToolTip(f"{APP_DISPLAY_NAME}\n{t('service_stopping')}")
        self._update_actions()
        self.run_action(lambda: shutdown_everything(self.client), self._on_exit_done)

    def _on_exit_done(self, ok: bool, error: str):
        self.busy = False
        if not ok:
            # 留着托盘：服务还在，图标消失会让人以为已经退干净了
            self.exiting = False
            self._stopping_on_purpose = False
            self._update_actions()
            QMessageBox.warning(None, t('error'), t('web_server_error', error=error))
            return
        self.tray.hide()
        self.quit_app()


def run_tray() -> int:
    lock = FileLock(tray_lock_path())
    if not lock.acquire():
        logger.info('托盘已经在运行')
        return 0

    set_language(load_config().get('general', 'language'))

    app = QApplication(sys.argv)
    # 关掉确认框之类的窗口时不能退出，托盘没有主窗口
    app.setQuitOnLastWindowClosed(False)

    client = ServiceClient()
    controller = TrayController(client, app_icon(), app.quit)

    monitor = ServiceMonitorThread(client)
    monitor.updated.connect(controller.on_service_update)
    monitor.start()

    watcher = SignalWatcherThread([TRAY_QUIT])
    watcher.fired.connect(lambda _kind: controller.exit_now())
    watcher.start()

    code = app.exec()

    monitor.requestInterruption()
    watcher.requestInterruption()
    monitor.wait(3000)
    watcher.wait(3000)
    lock.release()
    return code
