# -*- coding: utf-8 -*-
"""跨进程文件锁。进程退出（包括崩溃）时系统自动释放，不会留下需要手动清理的锁"""

import logging
import msvcrt
import os
import time

logger = logging.getLogger(__name__)


class FileLock:
    def __init__(self, path: str):
        self.path = path
        self._file = None

    @property
    def held(self) -> bool:
        return self._file is not None

    def acquire(self, timeout: float = 0.0) -> bool:
        """在 timeout 秒内获取锁，拿不到时返回 False"""
        if self._file is not None:
            return True
        deadline = time.monotonic() + timeout
        while True:
            lock_file = None
            try:
                lock_file = open(self.path, 'a+b')
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
                self._file = lock_file
                return True
            except OSError:
                if lock_file is not None:
                    lock_file.close()
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.05)

    def release(self):
        lock_file = self._file
        self._file = None
        if lock_file is None:
            return
        try:
            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            logger.warning('释放文件锁失败: %s', self.path, exc_info=True)
        finally:
            lock_file.close()

    def is_held_elsewhere(self) -> bool:
        """锁是否被其他进程（或其他 FileLock 实例）持有"""
        if self._file is not None:
            return False
        if not os.path.exists(self.path):
            return False
        if self.acquire():
            self.release()
            return False
        return True
