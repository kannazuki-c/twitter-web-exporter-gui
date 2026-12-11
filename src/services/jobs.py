# -*- coding: utf-8 -*-
"""
后台任务与状态事件

Job 保存一个后台任务的状态，状态读写都在 Job.lock 下进行。
JobManager 管理各类任务，并把“某类任务的状态变了”通知给 /api/events 事件流。

事件只携带“哪类任务变了”，由事件流取最新状态后推送，所以任务可以放心地高频调用 notify：
不会积压消息，变化再快也只会推送最新一份。
"""

import logging
import threading
import time
from contextlib import contextmanager
from typing import Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


class Job:
    """一类后台任务的当前状态。每次 begin() 开始一轮新任务，id 随之递增"""

    def __init__(self, kind: str, notify: Callable[[str], None]):
        self.kind = kind
        self._notify = notify
        self.lock = threading.RLock()
        self.cancel_event = threading.Event()
        self.id = 0
        self.state = 'idle'
        self.message = ''
        self.error = ''
        self.total = 0
        self.completed = 0
        self.failed = 0
        self.started_at = 0.0
        self.finished_at = 0.0

    def begin(self, state: str = 'running', message: str = '', total: int = 0) -> int:
        """开始新一轮任务并返回其 id；后台线程用这个 id 判断自己是否已被新任务取代"""
        with self.changing():
            self.id += 1
            self.state = state
            self.message = message
            self.error = ''
            self.total = total
            self.completed = 0
            self.failed = 0
            self.started_at = time.time()
            self.finished_at = 0.0
            self.cancel_event.clear()
            return self.id

    def finish(self, state: str, message: Optional[str] = None, error: Optional[str] = None):
        """把任务置为结束状态（completed / stopped / cancelled / error 等）"""
        with self.changing():
            self.state = state
            if message is not None:
                self.message = message
            if error is not None:
                self.error = error
            self.finished_at = time.time()

    def update(self, **fields):
        with self.changing():
            for key, value in fields.items():
                setattr(self, key, value)

    @contextmanager
    def changing(self):
        """修改多个字段：持锁执行，退出时通知一次"""
        with self.lock:
            yield self
        self._notify(self.kind)

    def notify(self):
        self._notify(self.kind)

    def request_cancel(self):
        self.cancel_event.set()
        self._notify(self.kind)

    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def snapshot(self) -> dict:
        with self.lock:
            return {
                'id': self.id,
                'kind': self.kind,
                'state': self.state,
                'message': self.message,
                'error': self.error,
                'total': self.total,
                'completed': self.completed,
                'failed': self.failed,
                'started_at': self.started_at,
                'finished_at': self.finished_at,
            }


class JobManager:
    """任务注册表和状态变化通知中心"""

    def __init__(self):
        self._jobs: Dict[str, Job] = {}
        self._providers: Dict[str, Callable[[], dict]] = {}
        self._versions: Dict[str, int] = {}
        self._cond = threading.Condition()
        self._closed = False

    def job(self, kind: str) -> Job:
        """取某类任务的 Job（不存在时创建）"""
        with self._cond:
            if kind not in self._jobs:
                self._jobs[kind] = Job(kind, self.notify)
                self._versions.setdefault(kind, 0)
            return self._jobs[kind]

    def register(self, kind: str, provider: Callable[[], dict]):
        """注册状态提供者：事件流和 /status 接口推送同一份数据"""
        with self._cond:
            self._providers[kind] = provider
            self._versions.setdefault(kind, 0)

    def submit(self, job: Optional[Job], target: Callable, *args, name: str = '') -> threading.Thread:
        """在后台线程执行 target；未捕获的异常记入日志并把任务标记为 error。

        必须用守护线程：备份或下载可能运行数小时，线程池的工作线程不是守护线程，会阻塞程序退出。
        """
        def run():
            try:
                target(*args)
            except Exception as exc:
                logger.exception('后台任务 %s 异常退出', name or getattr(job, 'kind', '?'))
                if job is not None:
                    job.finish('error', message=str(exc), error=str(exc))

        thread = threading.Thread(target=run, daemon=True, name=name or f'job-{getattr(job, "kind", "task")}')
        thread.start()
        return thread

    def notify(self, kind: str):
        with self._cond:
            self._versions[kind] = self._versions.get(kind, 0) + 1
            self._cond.notify_all()

    def kinds(self) -> List[str]:
        with self._cond:
            return list(self._providers)

    def status(self, kind: str) -> dict:
        with self._cond:
            provider = self._providers.get(kind)
        return provider() if provider else {}

    def wait_for_changes(self, seen: Dict[str, int], timeout: float) -> List[str]:
        """阻塞到有任务状态变化或超时，返回变化的任务类型，并更新 seen（调用方持有的已读版本）"""
        def changed() -> List[str]:
            return [kind for kind in self._providers if seen.get(kind) != self._versions.get(kind, 0)]

        with self._cond:
            kinds = changed()
            if not kinds and not self._closed:
                self._cond.wait(timeout)
                kinds = changed()
            for kind in kinds:
                seen[kind] = self._versions.get(kind, 0)
            return kinds

    @property
    def closed(self) -> bool:
        return self._closed

    def close(self):
        """唤醒所有等待者，让事件流结束"""
        with self._cond:
            self._closed = True
            self._cond.notify_all()
