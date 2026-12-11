# -*- coding: utf-8 -*-
"""推文列表、单条推文、删除与清除引用"""

import json
import logging
import os

from flask import Blueprint, Response, jsonify, request

from routes import list_filters, page_params, pagination, server

logger = logging.getLogger(__name__)

bp = Blueprint('tweets', __name__)


def _for_client(srv, tweets: list) -> list:
    """访客看不到媒体文件在宿主机上的路径"""
    if not srv.access.is_admin():
        for tweet in tweets:
            tweet['media_paths'] = []
            if tweet.get('quoted_tweet'):
                tweet['quoted_tweet']['media_paths'] = []
    return tweets


@bp.route('/api/tweets')
def get_tweets():
    """获取推文列表 API（使用数据库分页）"""
    srv = server()
    page, per_page = page_params(default_per_page=10, max_per_page=200)
    filters = list_filters()

    # “是否已下载”取决于磁盘，只能在应用层过滤：先只取 ID，分页后再读这一页的完整记录
    if request.args.get('has_undownloaded_media', '0') == '1':
        undownloaded_ids = srv.downloads.undownloaded_record_ids()
        rows = srv.db.get_record_ids(exclude_db=srv.deleted_db, **filters)
        doc_ids = [doc_id for doc_id, tweet_id in rows if tweet_id in undownloaded_ids]
        total = len(doc_ids)
        start = (page - 1) * per_page
        tweets = srv.db.get_by_doc_ids(doc_ids[start:start + per_page])
    else:
        tweets, total = srv.db.get_paginated(page=page, per_page=per_page, exclude_db=srv.deleted_db, **filters)

    return jsonify({
        'tweets': _for_client(srv, srv.presenter.tweets(tweets)),
        **pagination(page, per_page, total),
        'allow_delete': srv.can_delete()
    })


@bp.route('/api/tweet/<tweet_id>')
def get_tweet(tweet_id):
    """获取单条推文 API"""
    srv = server()
    if srv.is_deleted(tweet_id):
        return jsonify({'error': 'Tweet not found'}), 404

    tweet = srv.db.get_by_id(tweet_id)
    if tweet:
        return jsonify(_for_client(srv, [srv.presenter.tweet(tweet)])[0])
    return jsonify({'error': 'Tweet not found'}), 404


@bp.route('/api/tweet/<tweet_id>/raw')
def get_tweet_raw(tweet_id):
    """获取单条推文的原始 JSON（格式化文本，供“查看原始数据”使用）"""
    srv = server()
    if srv.is_deleted(tweet_id):
        return jsonify({'error': 'Tweet not found'}), 404
    tweet = srv.db.get_by_id(tweet_id)
    if not tweet:
        return jsonify({'error': 'Tweet not found'}), 404
    return Response(
        json.dumps(tweet, ensure_ascii=False, indent=2),
        mimetype='application/json; charset=utf-8'
    )


@bp.route('/api/tweet/<tweet_id>', methods=['DELETE'])
def delete_tweet(tweet_id):
    """删除推文 API"""
    srv = server()
    if not srv.allow_delete:
        return jsonify({'error': 'Delete operation is not allowed'}), 403

    # 获取删除方式：permanent（彻底删除）或 move（移动到deleted.db）
    delete_type = request.args.get('type', 'move')  # 默认移动到deleted.db
    # 是否同时删除媒体文件
    delete_media = request.args.get('delete_media', '0') == '1'

    # 检查推文是否存在
    tweet = srv.db.get_by_id(tweet_id)
    if not tweet:
        return jsonify({'error': 'Tweet not found'}), 404

    # 检查是否已在删除库中
    if srv.is_deleted(tweet_id):
        return jsonify({'error': 'Tweet already deleted'}), 400

    # 如果需要删除媒体文件，先获取媒体文件路径
    media_files_to_delete = []
    if delete_media:
        media_files_to_delete = srv.presenter.tweet(tweet, tags=[]).get('media_paths', [])

    try:
        if delete_type == 'permanent':
            # 彻底删除
            srv.db.remove(tweet_id=tweet_id)
        else:
            # 移动到deleted.db
            if not srv.deleted_db:
                return jsonify({'error': 'Deleted database not configured'}), 500
            # 清理临时字段后插入到删除数据库
            clean_tweet = {k: v for k, v in tweet.items() if not k.startswith('_') and k != 'doc_id'}
            srv.deleted_db.insert(clean_tweet)
            # 从主数据库删除
            srv.db.remove(tweet_id=tweet_id)

        # 删除媒体文件
        deleted_media_count = 0
        for file_path in media_files_to_delete:
            try:
                if os.path.exists(file_path):
                    os.remove(file_path)
                    deleted_media_count += 1
                    srv.media_index.discard(os.path.splitext(os.path.basename(file_path))[0])
            except Exception as e:
                # 媒体文件删除失败不影响整体结果，只记录日志
                logger.warning("删除媒体文件失败: %s, 错误: %s", file_path, e)

        return jsonify({
            'success': True,
            'message': 'Tweet deleted successfully',
            'deleted_media_count': deleted_media_count
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@bp.route('/api/tweet/<tweet_id>/locate')
def locate_tweet(tweet_id):
    """定位推文在非搜索模式下的页码 API"""
    srv = server()
    _page, per_page = page_params(default_per_page=10, max_per_page=200)

    # 检查推文是否存在
    if not srv.db.exists(tweet_id) or srv.is_deleted(tweet_id):
        return jsonify({'error': 'Tweet not found'}), 404

    # 获取推文在非搜索模式下的位置
    position = srv.db.get_tweet_position(tweet_id, exclude_db=srv.deleted_db)
    if position < 0:
        return jsonify({'error': 'Tweet not found'}), 404

    return jsonify({
        'success': True,
        'page': (position - 1) // per_page + 1,
        'position': position
    })


@bp.route('/api/tweet/<tweet_id>/clear_quote', methods=['POST'])
def clear_quote(tweet_id):
    """清除引用推文数据 API"""
    srv = server()
    if not srv.allow_delete:
        return jsonify({'error': 'This operation is not allowed'}), 403

    # 获取推文
    tweet = srv.db.get_by_id(tweet_id)
    if not tweet:
        return jsonify({'error': 'Tweet not found'}), 404

    # 检查是否有引用推文
    quoted_status = tweet.get('quoted_status')
    metadata = tweet.get('metadata', {})
    quoted_result = metadata.get('quoted_status_result', {}).get('result', {})

    if not quoted_status and not quoted_result:
        return jsonify({'error': 'This tweet has no quoted content'}), 400

    try:
        # 清除 quoted_status 和 metadata.quoted_status_result；full_text 里的引用链接保留原文
        if 'quoted_status' in tweet:
            del tweet['quoted_status']
        if 'metadata' in tweet and 'quoted_status_result' in tweet['metadata']:
            del tweet['metadata']['quoted_status_result']

        if srv.db.update(tweet_id, tweet):
            return jsonify({
                'success': True,
                'message': 'Quote data cleared successfully'
            })
        return jsonify({'error': 'Failed to update database'}), 500
    except Exception as e:
        return jsonify({'error': str(e)}), 500
