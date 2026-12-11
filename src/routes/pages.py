# -*- coding: utf-8 -*-
"""页面和静态资源"""

import os
import posixpath
import sys

from flask import Blueprint, abort, jsonify, render_template, send_from_directory

from i18n import get_language, get_translations
from routes import server
from version import APP_NAME

bp = Blueprint('pages', __name__)

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_SRC_DIR = os.path.join(_ROOT_DIR, 'src')


@bp.route('/favicon.ico')
def favicon():
    """提供 favicon 图标（兼容开发环境和 PyInstaller 打包后环境）"""
    base_path = sys._MEIPASS if getattr(sys, 'frozen', False) else _ROOT_DIR
    if os.path.exists(os.path.join(base_path, 'app.ico')):
        return send_from_directory(base_path, 'app.ico', mimetype='image/x-icon')
    abort(404)


@bp.route('/')
def index():
    """主页：把权限和国际化信息注入到模板中，供前端使用"""
    srv = server()
    current_lang = get_language()
    return render_template(
        'index.html',
        allow_delete=srv.can_delete(),
        is_admin=srv.access.is_admin(),
        username=srv.access.current_username(),
        login_enabled=srv.access.login_enabled,
        current_lang=current_lang,
        translations=get_translations(current_lang)
    )


@bp.route('/manifest.webmanifest')
def manifest():
    """PWA 清单：支持“添加到主屏幕”"""
    response = jsonify({
        'name': APP_NAME.upper(),
        'short_name': APP_NAME.upper(),
        'start_url': '/',
        'scope': '/',
        'display': 'standalone',
        'background_color': '#111827',
        'theme_color': '#111827',
        'icons': [
            {'src': '/res/icons/icon-192.png', 'sizes': '192x192', 'type': 'image/png'},
            {'src': '/res/icons/icon-512.png', 'sizes': '512x512', 'type': 'image/png'},
        ],
    })
    response.mimetype = 'application/manifest+json'
    return response


@bp.route('/res/<path:filename>')
def serve_res(filename):
    """提供静态资源"""
    base_path = sys._MEIPASS if getattr(sys, 'frozen', False) else _SRC_DIR
    res_path = os.path.join(base_path, 'web', 'res')

    # 安全检查
    # 注意：这里是 URL 路径（始终使用 /），不要用 os.path.normpath 否则在 Windows 会变成反斜杠，
    # 传给 send_from_directory 可能导致找不到子目录文件（例如 vendor/foo.js -> vendor\\foo.js）。
    safe_path = posixpath.normpath(filename.replace('\\', '/'))
    if safe_path.startswith('..') or safe_path.startswith('/') or safe_path.startswith('\\'):
        abort(404)
    if '/..' in f'/{safe_path}':
        abort(404)

    file_path = os.path.join(res_path, *safe_path.split('/'))
    if os.path.exists(file_path):
        # mimetype 显式指定：Windows 注册表里 .js 的类型可能被改成 text/plain，而 ES 模块对此很严格
        mimetype = 'text/javascript' if safe_path.endswith('.js') else None
        return send_from_directory(res_path, safe_path, mimetype=mimetype)

    abort(404)
