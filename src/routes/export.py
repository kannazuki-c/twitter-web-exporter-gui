# -*- coding: utf-8 -*-
"""把当前筛选结果导出为 zip 下载"""

import time

from flask import Blueprint, Response, jsonify, request

from routes import list_filters, server

bp = Blueprint('export', __name__)


def _plan():
    """筛选参数与 /api/tweets、/api/media 相同；mode 决定按推文还是按媒体筛选"""
    mode = request.args.get('mode', 'timeline', type=str)
    return server().exports.plan(
        mode='gallery' if mode == 'gallery' else 'timeline',
        filters=list_filters(),
        media_type=request.args.get('type', 'all', type=str),
        undownloaded=request.args.get('has_undownloaded_media', '0') == '1',
        include_media=request.args.get('include_media', '1') == '1',
    )


@bp.route('/api/export/summary')
def export_summary():
    """导出前先告诉用户会打包多少推文、多少文件、多大"""
    return jsonify(_plan().summary())


@bp.route('/api/export/zip')
def export_zip():
    plan = _plan()
    filename = time.strftime('twegui-export-%Y%m%d-%H%M%S.zip')
    return Response(
        server().exports.stream(plan),
        mimetype='application/zip',
        headers={
            'Content-Disposition': f'attachment; filename="{filename}"',
            'Cache-Control': 'no-store',
            'X-Content-Type-Options': 'nosniff',
        },
        direct_passthrough=True,
    )
