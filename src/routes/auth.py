# -*- coding: utf-8 -*-
"""访问控制拦截、登录、退出"""

from flask import Blueprint, Response, jsonify, redirect, render_template, request, session, url_for

from i18n import get_language, get_translations
from routes import server
from services.access_control import sanitize_next_path, session_fingerprint

bp = Blueprint('auth', __name__)


def _translation(key: str) -> str:
    value = get_translations(get_language()).get(key, '')
    return value if isinstance(value, str) and value else key


@bp.before_app_request
def check_access_control():
    """第一层 IP 白名单，第二层用户登录，然后是 CSRF 和角色"""
    access = server().access
    is_api = request.path.startswith('/api/')

    if not access.is_ip_allowed():
        client_ip = access.client_ip() or 'unknown'
        if is_api:
            return jsonify({'error': f'Access denied for IP: {client_ip}'}), 403
        return Response(f'Access denied for IP: {client_ip}', status=403, mimetype='text/plain; charset=utf-8')

    if not access.is_login_satisfied():
        if is_api:
            return jsonify({'error': 'Authentication required', 'login_required': True}), 401
        next_path = request.full_path if request.query_string else request.path
        return redirect(url_for('auth.login', next=sanitize_next_path(next_path)))

    if not access.passes_csrf_check():
        return jsonify({'error': 'Missing X-Requested-With header'}), 403

    if access.requires_admin(request.method, request.path) and not access.is_admin():
        return jsonify({'error': 'Administrator role required', 'admin_required': True}), 403

    return None


@bp.route('/login', methods=['GET', 'POST'])
def login():
    """登录页面"""
    access = server().access
    if not access.login_enabled:
        return redirect(url_for('pages.index'))

    error_message = ''
    status_code = 200
    next_path = sanitize_next_path(request.values.get('next', '/'))

    if request.method == 'POST':
        username = '' if request.form.get('username') is None else str(request.form.get('username'))
        password = '' if request.form.get('password') is None else str(request.form.get('password'))
        next_path = sanitize_next_path(request.form.get('next', '/'))
        client_ip = access.client_ip()

        retry_after = access.throttle.retry_after(client_ip)
        if retry_after:
            error_message = _translation('access_login_too_many_attempts').replace('{seconds}', str(retry_after))
            status_code = 429
        else:
            account = access.verify(username, password)
            if account:
                access.throttle.record_success(client_ip)
                session.clear()
                session.permanent = True
                session['access_control_authenticated'] = True
                session['access_control_username'] = username
                session['access_control_account'] = session_fingerprint(account)
                return redirect(next_path)
            access.throttle.record_failure(client_ip)
            error_message = _translation('access_login_invalid_credentials')
            status_code = 401

    if access.session_account() is not None:
        return redirect(next_path)

    current_lang = get_language()
    return render_template(
        'login.html',
        current_lang=current_lang,
        i18n=get_translations(current_lang),
        error_message=error_message,
        next_path=next_path,
        accounts_configured=access.accounts_configured
    ), status_code


@bp.route('/logout', methods=['GET', 'POST'])
def logout():
    """退出登录"""
    session.clear()
    if server().access.login_enabled:
        return redirect(url_for('auth.login'))
    return redirect(url_for('pages.index'))
