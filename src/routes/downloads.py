# -*- coding: utf-8 -*-
"""媒体下载"""

import os

from flask import Blueprint, jsonify

from routes import json_body, server

bp = Blueprint('downloads', __name__)


@bp.route('/api/download/status')
def get_download_status():
    """获取下载状态"""
    return jsonify(server().downloads.status())


@bp.route('/api/download/config')
def get_download_config():
    """获取下载配置（批号和现有目录）"""
    from app_config import load_config

    config = load_config()
    base_path = config.get('download', 'base_path', fallback='')

    # 获取 downloads 目录下的所有第一层目录
    existing_dirs = []
    if base_path and os.path.exists(base_path):
        try:
            existing_dirs = [
                item for item in os.listdir(base_path) if os.path.isdir(os.path.join(base_path, item))
            ]
            # 按名称排序（通常是年份.G批号格式，会按时间顺序排列）
            existing_dirs.sort(reverse=True)
        except Exception:
            pass

    return jsonify({
        'batch_number': config.get('download', 'batch_number', fallback='1'),
        'base_path': base_path,
        'pbs_404_retry_enabled': config.getboolean('download', 'pbs_404_retry_enabled', fallback=True),
        'existing_dirs': existing_dirs
    })


@bp.route('/api/download/tasks')
def get_download_tasks():
    """获取待下载的媒体任务列表"""
    srv = server()
    try:
        # 每次检查前都刷新媒体索引，确保“未下载”判断尽量准确
        # （用户可能在外部手动移动/删除/新增下载文件）
        srv.media_index.refresh()

        tasks = srv.downloads.collect_tasks('all')
        photo_tasks = [task for task in tasks if task['file_type'] == 'photo']
        video_tasks = [task for task in tasks if task['file_type'] == 'video']

        return jsonify({
            'success': True,
            'photo_count': len(photo_tasks),
            'video_count': len(video_tasks),
            'photo_tasks': photo_tasks,
            'video_tasks': video_tasks
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@bp.route('/api/download/start', methods=['POST'])
def start_download():
    """启动媒体下载"""
    data = json_body()
    result, status_code = server().downloads.start(
        batch_number=data.get('batch_number', '1'),
        download_type=data.get('type', 'all'),  # all, photo, video
        pbs_404_retry_enabled=data.get('pbs_404_retry_enabled', None)
    )
    return jsonify(result), status_code


@bp.route('/api/download/stop', methods=['POST'])
def stop_download():
    """停止下载"""
    result, status_code = server().downloads.stop(message='Download stopped')
    return jsonify(result), status_code
