# -*- coding: utf-8 -*-
"""
日志初始化：写入运行目录下 logs/twegui.log（按大小轮转）。

打包版本没有控制台（console=False），print 的内容会直接丢失，所以统一走 logging。
"""

import logging
import os
import sys
import threading
from logging.handlers import RotatingFileHandler

LOG_FORMAT = '%(asctime)s %(levelname)-7s [%(threadName)s] %(name)s: %(message)s'

_configured = False


def get_log_dir() -> str:
    return os.path.join(os.getcwd(), 'logs')


def setup_logging(file_name: str = 'twegui.log', level: int = logging.INFO) -> str:
    """初始化根 logger，返回日志文件路径；重复调用无副作用

    后台服务和桌面窗口各写各的文件：两个进程共用一个文件时，轮转会因为文件被占用而失败。
    """
    global _configured
    log_path = os.path.join(get_log_dir(), file_name)
    if _configured:
        return log_path
    _configured = True

    os.makedirs(get_log_dir(), exist_ok=True)
    root = logging.getLogger()
    root.setLevel(level)
    formatter = logging.Formatter(LOG_FORMAT)

    file_handler = RotatingFileHandler(log_path, maxBytes=5 * 1024 * 1024, backupCount=5, encoding='utf-8')
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    # 开发环境下同时输出到控制台；打包后的窗口程序 sys.stderr 为 None
    if sys.stderr is not None:
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(formatter)
        root.addHandler(console_handler)

    # werkzeug 每个请求都会打一行访问日志，只保留错误
    logging.getLogger('werkzeug').setLevel(logging.ERROR)

    # 未捕获的异常（含后台线程）也写进日志，否则窗口程序里会悄无声息地丢失
    def _log_uncaught(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        logging.getLogger('uncaught').critical('未捕获的异常', exc_info=(exc_type, exc_value, exc_tb))

    def _log_thread_uncaught(args):
        if args.exc_type is SystemExit:
            return
        logging.getLogger('uncaught').critical(
            '线程 %s 中未捕获的异常', getattr(args.thread, 'name', '?'),
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback)
        )

    sys.excepthook = _log_uncaught
    threading.excepthook = _log_thread_uncaught
    return log_path
