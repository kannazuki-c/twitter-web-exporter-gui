# -*- coding: utf-8 -*-
"""服务器配置、索引刷新、重启"""

from flask import Blueprint, jsonify

from routes import server

bp = Blueprint('system', __name__)


@bp.route('/api/config')
def get_config():
    """获取服务器配置 API"""
    srv = server()
    access = srv.access
    config = {
        'allow_delete': srv.can_delete(),
        'access_login_enabled': access.login_enabled,
        'role': access.current_role(),
        'username': access.current_username(),
    }
    if access.is_admin():
        config['access_whitelist_enabled'] = access.whitelist_enabled
        config['access_whitelist_ips'] = access.whitelist_ips
    return jsonify(config)


@bp.route('/api/refresh_cache', methods=['POST'])
def refresh_cache():
    """刷新媒体索引 API"""
    srv = server()
    try:
        srv.media_index.refresh()
        srv.profile_images.build()
        return jsonify({
            'success': True,
            'message': 'Media index refreshed successfully'
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@bp.route('/api/restart', methods=['POST'])
def restart_server():
    """阻塞式重启 Web 服务器（请求一直等待到成功/失败）"""
    import webserver

    # 后台服务里按进程重启：原地重建可能失败，而进程还拿着锁，窗口就再也控制不了它
    control = webserver.get_service_control()
    if control is not None:
        control.request_stop(relaunch=True)
        return jsonify({'success': True, 'message': 'Service is restarting', 'relaunching': True})

    try:
        success, result = webserver.restart_web_server()
        if success:
            return jsonify({
                'success': True,
                'message': 'Server restarted successfully',
                'url': result
            })
        return jsonify({
            'success': False,
            'error': str(result)
        }), 500
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@bp.route('/api/restart_app', methods=['POST'])
def restart_main_app():
    """退出当前 twegui 进程并启动新实例（由主窗口在主线程完成清理与 Popen）"""
    import webserver

    try:
        if not webserver.request_app_restart():
            return jsonify({
                'success': False,
                'error': 'Restart callback not registered'
            }), 503
        return jsonify({
            'success': True,
            'message': 'Main application restart requested'
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500
