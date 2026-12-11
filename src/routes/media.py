# -*- coding: utf-8 -*-
"""画廊列表，以及媒体、缩略图、头像文件"""

import os
import re

from flask import Blueprint, abort, jsonify, request, send_from_directory

from routes import list_filters, page_params, pagination, server
from services.media_probe import is_partial_download_path

bp = Blueprint('media', __name__)


@bp.route('/api/media')
def get_media():
    """获取媒体列表 API（画廊模式），全部在 media 表上查询"""
    srv = server()
    page, per_page = page_params(default_per_page=50, max_per_page=1000)

    def is_undownloaded(row: dict) -> bool:
        return not srv.media_index.is_downloaded(row['media_id'], row['type'])

    rows, total = srv.db.query_media(
        page=page,
        per_page=per_page,
        media_type=request.args.get('type', 'all', type=str),  # all, photo, video
        exclude_db=srv.deleted_db,
        keep=is_undownloaded if request.args.get('has_undownloaded_media', '0') == '1' else None,
        **list_filters()
    )
    return jsonify({
        'media': srv.presenter.gallery_items(rows),
        **pagination(page, per_page, total)
    })


@bp.route('/media/<path:filename>')
def serve_media(filename):
    """提供媒体文件服务"""
    srv = server()
    if not srv.media_path or not os.path.exists(srv.media_path):
        abort(404)

    # 安全检查：防止路径遍历攻击
    safe_path = os.path.normpath(filename)
    if safe_path.startswith('..') or safe_path.startswith('/') or safe_path.startswith('\\'):
        abort(404)

    # 文件名（不带路径和扩展名）在媒体索引里查找
    base_name = os.path.splitext(os.path.basename(safe_path))[0]
    found_file = srv.media_index.find(base_name)
    if not found_file:
        abort(404)
    if is_partial_download_path(found_file):
        abort(404)
    if os.path.splitext(found_file)[1].lower() == '.mp4' and not srv.probe.is_playable_mp4(found_file):
        abort(404)

    resp = send_from_directory(os.path.dirname(found_file), os.path.basename(found_file))

    # 浏览器缓存策略：由前端设置写入 cookie，后端在 /media 响应里读取并设置 Cache-Control
    # maxage: 较长 max-age；immutable: 较长 max-age + immutable；no_store: 不缓存
    policy = (request.cookies.get('twegui_mediaCachePolicy') or '').strip()
    if policy == 'maxage':
        resp.headers['Cache-Control'] = 'public, max-age=31536000'
    elif policy == 'immutable':
        resp.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
    elif policy == 'no_store':
        resp.headers['Cache-Control'] = 'no-store'
        resp.headers['Pragma'] = 'no-cache'
        resp.headers['Expires'] = '0'

    return resp


@bp.route('/thumbs/<video_id>.jpg')
def serve_video_thumbnail(video_id):
    """提供视频缩略图服务"""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", video_id or ''):
        abort(404)
    thumb_path = server().thumbnails.thumbnail_path(video_id)
    if not thumb_path or not os.path.exists(thumb_path):
        abort(404)

    resp = send_from_directory(os.path.dirname(thumb_path), os.path.basename(thumb_path))

    # 缩略图属于稳定静态资源，可长缓存
    resp.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
    return resp


@bp.route('/profile/<user_id>')
def serve_profile_image(user_id):
    """提供本地头像服务"""
    file_path = server().profile_images.find(user_id)
    if file_path:
        return send_from_directory(os.path.dirname(file_path), os.path.basename(file_path))

    # 未找到时返回 404，前端的 onerror 会回退到 Twitter CDN
    abort(404)
