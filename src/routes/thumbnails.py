# -*- coding: utf-8 -*-
"""视频缩略图任务"""

from flask import Blueprint, jsonify

from routes import json_body, server

bp = Blueprint('thumbnails', __name__)


def _result(success: bool, message: str, error_status: int):
    status = server().thumbnails.status()
    status.update({'success': success, 'message': message})
    return jsonify(status), (200 if success else error_status)


@bp.route('/api/thumbnail/status')
def get_thumbnail_status():
    """获取视频缩略图任务状态"""
    return jsonify(server().thumbnails.status())


@bp.route('/api/thumbnail/start', methods=['POST'])
def start_thumbnail_tasks():
    """开始（或重启）视频缩略图任务"""
    success, message = server().thumbnails.start(force=bool(json_body().get('force', False)))
    return _result(success, message, 500)


@bp.route('/api/thumbnail/pause', methods=['POST'])
def pause_thumbnail_tasks():
    """暂停视频缩略图任务"""
    success, message = server().thumbnails.pause()
    return _result(success, message, 400)


@bp.route('/api/thumbnail/resume', methods=['POST'])
def resume_thumbnail_tasks():
    """继续视频缩略图任务"""
    success, message = server().thumbnails.resume()
    return _result(success, message, 400)


@bp.route('/api/thumbnail/stop', methods=['POST'])
def stop_thumbnail_tasks():
    """停止视频缩略图任务"""
    success, message = server().thumbnails.stop()
    return _result(success, message, 400)


@bp.route('/api/thumbnail/delete', methods=['POST'])
def delete_thumbnail_tasks():
    """删除视频缩略图任务及缩略图文件"""
    success, message = server().thumbnails.delete(delete_files=bool(json_body().get('delete_files', True)))
    return _result(success, message, 500)
