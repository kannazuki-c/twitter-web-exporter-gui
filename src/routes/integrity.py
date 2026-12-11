# -*- coding: utf-8 -*-
"""媒体完整性检查"""

from flask import Blueprint, jsonify

from routes import json_body, server

bp = Blueprint('integrity', __name__)


@bp.route('/api/media_integrity/status')
def get_media_integrity_status():
    """获取媒体完整性检查状态"""
    return jsonify(server().integrity.status())


@bp.route('/api/media_integrity/start', methods=['POST'])
def start_media_integrity_check():
    """开始媒体完整性检查（同时只允许一个任务）"""
    integrity = server().integrity
    mode = str(json_body().get('mode') or '').strip().lower()
    success, error_code = integrity.start(mode)
    status = integrity.status()
    status.update({'success': success, 'error_code': error_code})
    if success:
        return jsonify(status)
    return jsonify(status), (409 if error_code == 'busy' else 400)


@bp.route('/api/media_integrity/cancel', methods=['POST'])
def cancel_media_integrity_check():
    """取消正在进行的媒体完整性检查"""
    integrity = server().integrity
    success, error_code = integrity.cancel()
    status = integrity.status()
    status.update({'success': success, 'error_code': error_code})
    return jsonify(status), (200 if success else 400)


@bp.route('/api/media_integrity/delete', methods=['POST'])
def delete_media_integrity_files():
    """删除不合格媒体文件（不删推文记录，并清理旁边的 .aria2）"""
    integrity = server().integrity
    result = integrity.delete_files(json_body().get('paths') or [])
    status = integrity.status()
    status.update(result)
    http_status = 200 if result.get('success') else (409 if result.get('error_code') == 'busy' else 400)
    return jsonify(status), http_status
