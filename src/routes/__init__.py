# -*- coding: utf-8 -*-
"""Web 路由，按功能拆成 Blueprint。路由只解析请求和组织响应，业务逻辑在 services/ 下。"""

from flask import current_app, request


def server():
    """当前应用对应的 WebServer 实例"""
    return current_app.extensions['twegui']


def json_body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def page_params(default_per_page: int, max_per_page: int) -> tuple:
    page = max(1, request.args.get('page', 1, type=int))
    per_page = request.args.get('per_page', default_per_page, type=int)
    return page, max(1, min(per_page, max_per_page))


def pagination(page: int, per_page: int, total: int) -> dict:
    total_pages = (total + per_page - 1) // per_page if total > 0 else 1
    return {
        'page': page,
        'per_page': per_page,
        'total': total,
        'total_pages': total_pages,
        'has_prev': page > 1,
        'has_next': page < total_pages,
    }


def list_filters() -> dict:
    """时间线和画廊共用的筛选参数：关键词、作者（精确匹配）、标签"""
    author_key = request.args.get('author_key', None, type=str)
    author_value = request.args.get('author_value', None, type=str)
    if author_key not in ('screen_name', 'name', 'user_id') or not author_value:
        author_key = author_value = None
    return {
        'search_keyword': request.args.get('q', None, type=str),
        'search_in_name': request.args.get('in_name', '0') == '1',
        'search_in_screen_name': request.args.get('in_screen_name', '0') == '1',
        'search_in_text': request.args.get('in_text', '0') == '1',
        'author_key': author_key,
        'author_value': author_value,
        'tag_id': request.args.get('tag', None, type=int),
    }


def register_routes(app):
    from routes import (
        auth, backup, downloads, events, export, integrity, library, media, pages, service, system, thumbnails,
        tweets
    )

    for module in (auth, pages, tweets, media, library, system, service, downloads, thumbnails, integrity,
                   backup, events, export):
        app.register_blueprint(module.bp)
