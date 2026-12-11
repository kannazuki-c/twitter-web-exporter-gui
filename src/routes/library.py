# -*- coding: utf-8 -*-
"""收藏整理：作者、标签、仪表盘"""

import os

from flask import Blueprint, jsonify, request

from routes import json_body, page_params, pagination, server
from services.tweet_presenter import full_profile_image_url

bp = Blueprint('library', __name__)

_MAX_TAG_NAME_LENGTH = 50


def _tag_name(value) -> str:
    name = str(value or '').strip()
    return name if 0 < len(name) <= _MAX_TAG_NAME_LENGTH else ''


@bp.route('/api/authors')
def get_authors():
    """作者列表：头像、推文数、媒体数"""
    srv = server()
    page, per_page = page_params(default_per_page=60, max_per_page=200)
    authors, total = srv.db.list_authors(
        page=page,
        per_page=per_page,
        keyword=request.args.get('q', None, type=str),
        sort=request.args.get('sort', 'tweets', type=str),
        exclude_db=srv.deleted_db
    )
    for author in authors:
        author['profile_image_url'] = full_profile_image_url(author.get('profile_image_url') or '')
        author['media_count'] = author.get('media_count') or 0
    return jsonify({'authors': authors, **pagination(page, per_page, total)})


@bp.route('/api/tags')
def get_tags():
    return jsonify({'tags': server().db.list_tags()})


@bp.route('/api/tags', methods=['POST'])
def create_tag():
    name = _tag_name(json_body().get('name'))
    if not name:
        return jsonify({'error': 'Invalid tag name'}), 400
    return jsonify({'success': True, 'tag': server().db.create_tag(name)})


@bp.route('/api/tags/<int:tag_id>', methods=['PUT'])
def rename_tag(tag_id):
    name = _tag_name(json_body().get('name'))
    if not name:
        return jsonify({'error': 'Invalid tag name'}), 400
    if not server().db.rename_tag(tag_id, name):
        return jsonify({'error': 'Tag not found or name already in use'}), 409
    return jsonify({'success': True})


@bp.route('/api/tags/<int:tag_id>', methods=['DELETE'])
def delete_tag(tag_id):
    if not server().db.delete_tag(tag_id):
        return jsonify({'error': 'Tag not found'}), 404
    return jsonify({'success': True})


@bp.route('/api/tweet/<tweet_id>/tags', methods=['POST'])
def add_tweet_tag(tweet_id):
    """给推文加标签：传 tag_id，或传 name（不存在时自动创建）"""
    db = server().db
    if not db.exists(tweet_id):
        return jsonify({'error': 'Tweet not found'}), 404

    data = json_body()
    tag_id = data.get('tag_id')
    if tag_id is None:
        name = _tag_name(data.get('name'))
        if not name:
            return jsonify({'error': 'Invalid tag name'}), 400
        tag_id = db.create_tag(name)['id']
    if not isinstance(tag_id, int) or not db.set_tweet_tag(tweet_id, tag_id, True):
        return jsonify({'error': 'Tag not found'}), 404
    return jsonify({'success': True, 'tags': db.get_tags_for_tweets([tweet_id]).get(tweet_id, [])})


@bp.route('/api/tweet/<tweet_id>/tags/<int:tag_id>', methods=['DELETE'])
def remove_tweet_tag(tweet_id, tag_id):
    db = server().db
    if not db.set_tweet_tag(tweet_id, tag_id, False):
        return jsonify({'error': 'Tag not found'}), 404
    return jsonify({'success': True, 'tags': db.get_tags_for_tweets([tweet_id]).get(tweet_id, [])})


def _file_size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


@bp.route('/api/dashboard')
def get_dashboard():
    """数据健康概览"""
    srv = server()
    tasks = srv.downloads.collect_tasks('all')
    return jsonify({
        **srv.db.get_stats(exclude_db=srv.deleted_db),
        'deleted_tweets': srv.deleted_db.count() if srv.deleted_db else 0,
        'undownloaded_photos': sum(1 for task in tasks if task['file_type'] == 'photo'),
        'undownloaded_videos': sum(1 for task in tasks if task['file_type'] == 'video'),
        'disk_usage': srv.media_index.disk_usage(),
        # WAL 模式下最近的写入还在 -wal 文件里，只看主文件会偏小
        'database_size': _file_size(srv.db.db_path) + _file_size(srv.db.db_path + '-wal'),
        'last_backup_at': srv.backup.last_sync_at(),
    })
