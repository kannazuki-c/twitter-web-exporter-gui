# -*- coding: utf-8 -*-
"""备份同步"""

from flask import Blueprint, jsonify

from routes import server

bp = Blueprint('backup', __name__)


@bp.route('/api/backup/check')
def check_backup():
    """检查备份同步状态"""
    try:
        return jsonify(server().backup.check())
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@bp.route('/api/backup/sync', methods=['POST'])
def start_backup_sync():
    """启动备份同步"""
    try:
        result = server().backup.start()
        return jsonify(result), (200 if result.get('success') else 409)
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@bp.route('/api/backup/progress')
def get_backup_progress():
    """获取备份同步进度"""
    return jsonify(server().backup.status())


@bp.route('/api/backup/cancel', methods=['POST'])
def cancel_backup_sync():
    """取消备份同步"""
    try:
        server().backup.cancel()
        return jsonify({
            'success': True,
            'message': 'Sync cancelled'
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500
