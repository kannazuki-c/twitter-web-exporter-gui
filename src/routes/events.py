# -*- coding: utf-8 -*-
"""统一的后台任务事件流（SSE），替代前端对各个 /status 接口的轮询"""

import json
import time

from flask import Blueprint, Response

from routes import server

bp = Blueprint('events', __name__)

_KEEPALIVE_SECONDS = 15
# 两次推送之间的最小间隔：任务状态变化再快，也只按这个频率推最新状态
_MIN_PUSH_INTERVAL = 0.25


def _encode(kind: str, status: dict) -> str:
    payload = json.dumps({'kind': kind, 'status': status}, ensure_ascii=False)
    return f'event: job\ndata: {payload}\n\n'


@bp.route('/api/events')
def job_events():
    """连接时先推送全部任务的当前状态，之后只推送变化"""
    jobs = server().jobs

    def generate():
        seen = {}
        last_sent = {}

        yield 'retry: 2000\n\n'

        for kind in jobs.kinds():
            seen[kind] = -1
        while not jobs.closed:
            changed = jobs.wait_for_changes(seen, timeout=_KEEPALIVE_SECONDS)
            if not changed:
                yield ': keep-alive\n\n'
                continue
            for kind in changed:
                message = _encode(kind, jobs.status(kind))
                if message != last_sent.get(kind):
                    last_sent[kind] = message
                    yield message
            time.sleep(_MIN_PUSH_INTERVAL)

    headers = {
        'Cache-Control': 'no-cache',
        'X-Accel-Buffering': 'no'
    }
    return Response(generate(), mimetype='text/event-stream', headers=headers)
