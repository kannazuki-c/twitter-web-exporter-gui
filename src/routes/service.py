# -*- coding: utf-8 -*-
"""桌面窗口控制后台服务的接口：只接受本机请求，并且要带服务启动时生成的令牌"""

import hmac
import os

from flask import Blueprint, abort, jsonify, request

from routes import server
from service_client import TOKEN_HEADER
from services.access_control import is_loopback_ip
from version import APP_VERSION

bp = Blueprint('service', __name__)

# 这些任务进行中时停止服务会打断它们，桌面窗口要先提示
_ACTIVE_STATES = {
    'download': ('downloading',),
    'integrity': ('running',),
    'backup': ('syncing',),
}


def _control():
    import webserver

    return webserver.get_service_control()


@bp.before_request
def require_token():
    control = _control()
    token = request.headers.get(TOKEN_HEADER, '')
    allowed = (
        control is not None
        and is_loopback_ip(server().access.client_ip())
        and hmac.compare_digest(token.encode('utf-8'), control.token.encode('utf-8'))
    )
    if not allowed:
        abort(404)


def _active_jobs(jobs) -> list:
    active = []
    for kind, states in _ACTIVE_STATES.items():
        if kind in jobs.kinds() and str(jobs.status(kind).get('state', '')) in states:
            active.append(kind)
    return active


@bp.route('/api/service/status')
def status():
    import aria2_manager
    import webserver
    from service_host import memory_usage_mb

    srv = server()
    manager = aria2_manager.global_aria2_manager
    return jsonify({
        'pid': os.getpid(),
        'version': APP_VERSION,
        'started_at': _control().started_at,
        'memory_mb': memory_usage_mb(),
        'url': webserver.get_server_url(),
        'aria2': bool(manager and manager.api),
        'media_index_ready': srv.media_index.ready,
        'thumbnail': srv.thumbnails.status(),
        'active_jobs': _active_jobs(srv.jobs),
    })


@bp.route('/api/service/reload', methods=['POST'])
def reload_config():
    _control().reload()
    return jsonify({'success': True})


@bp.route('/api/service/stop', methods=['POST'])
def stop():
    _control().request_stop()
    return jsonify({'success': True})
