"""访问控制：账户哈希与迁移、登录、限流、角色、CSRF"""
import base64
import json

import pytest

from services.access_control import (
    AccessControl, ACCOUNTS_CONFIG_KEY, LEGACY_ACCOUNTS_CONFIG_KEY, LoginThrottle, decode_login_accounts,
    encode_login_accounts, load_anonymous_role, load_login_accounts, normalize_login_accounts,
    normalize_whitelist_ips, sanitize_next_path
)

ACCOUNTS = [
    {'username': 'root', 'password': 'pw-admin', 'role': 'admin'},
    {'username': 'guest', 'password': 'pw-guest', 'role': 'viewer'},
]


# ---- 纯函数 ----

@pytest.mark.parametrize('value, expected', [
    ('192.168.1.1, 192.168.1.1;10.0.0.1', ['192.168.1.1', '10.0.0.1']),
    (['::ffff:1.2.3.4'], ['1.2.3.4']),
    ('not-an-ip', []),
    (None, []),
    (123, []),
])
def test_normalize_whitelist_ips(value, expected):
    assert normalize_whitelist_ips(value) == expected


@pytest.mark.parametrize('path, expected', [
    ('/gallery?a=1', '/gallery?a=1'),
    ('', '/'),
    ('https://evil.example/', '/'),
    ('//evil.example/', '/'),
    ('/\\evil.example/', '/'),
    ('/login?next=/x', '/'),
    ('/logout', '/'),
])
def test_sanitize_next_path(path, expected):
    assert sanitize_next_path(path) == expected


def test_accounts_never_keep_plaintext():
    accounts = normalize_login_accounts(ACCOUNTS)
    assert all(set(a) == {'username', 'password_hash', 'role'} for a in accounts)
    assert 'pw-admin' not in json.dumps(accounts)
    assert 'pw-admin' not in base64.b64decode(encode_login_accounts(accounts)).decode('utf-8')


def test_normalize_is_idempotent():
    accounts = normalize_login_accounts(ACCOUNTS)
    assert normalize_login_accounts(accounts) == accounts


def test_encode_decode_round_trip():
    accounts = normalize_login_accounts(ACCOUNTS)
    assert decode_login_accounts(encode_login_accounts(accounts)) == accounts


def test_duplicate_plaintext_accounts_collapse():
    assert len(normalize_login_accounts([('a', 'b'), ('a', 'b'), ('a', 'c')])) == 2


def test_unknown_role_falls_back_to_admin():
    assert normalize_login_accounts([{'username': 'a', 'password': 'b', 'role': 'owner'}])[0]['role'] == 'admin'


def test_decode_rejects_garbage():
    assert decode_login_accounts('') == []
    assert decode_login_accounts('@@@') == []


def _legacy_text(accounts) -> str:
    return base64.b64encode(json.dumps(accounts).encode('utf-8')).decode('ascii')


def test_legacy_plaintext_accounts_are_migrated():
    from downloader import load_config, update_config

    update_config({'webserver': {
        LEGACY_ACCOUNTS_CONFIG_KEY: _legacy_text([{'username': 'old', 'password': 'secret'}]),
    }})

    accounts = load_login_accounts(load_config())

    assert [(a['username'], a['role']) for a in accounts] == [('old', 'admin')]
    config = load_config()
    assert config.get('webserver', LEGACY_ACCOUNTS_CONFIG_KEY) == '', '明文必须从配置里清除'
    assert config.get('webserver', ACCOUNTS_CONFIG_KEY) != ''
    with open('twegui_conf.ini', encoding='utf-8') as f:
        text = f.read()
    assert 'secret' not in base64.b64decode(config.get('webserver', ACCOUNTS_CONFIG_KEY)).decode('utf-8')
    assert _legacy_text([{'username': 'old', 'password': 'secret'}]) not in text

    # 迁移后的账户能登录
    access = AccessControl()
    access.configure(False, login_enabled=True, login_accounts=load_login_accounts(load_config()))
    assert access.verify('old', 'secret') is not None
    assert access.verify('old', 'wrong') is None


def test_load_login_accounts_prefers_new_key():
    from downloader import load_config, update_config

    update_config({'webserver': {
        ACCOUNTS_CONFIG_KEY: encode_login_accounts([{'username': 'new', 'password': 'x'}]),
    }})
    assert [a['username'] for a in load_login_accounts(load_config())] == ['new']


def test_load_anonymous_role_rejects_unknown_value():
    from downloader import load_config, update_config

    assert load_anonymous_role(load_config()) == 'admin'
    update_config({'webserver': {'access_anonymous_role': 'viewer'}})
    assert load_anonymous_role(load_config()) == 'viewer'
    update_config({'webserver': {'access_anonymous_role': 'root'}})
    assert load_anonymous_role(load_config()) == 'admin'


@pytest.mark.parametrize('method, path, expected', [
    ('GET', '/api/tweets', False),
    ('GET', '/api/media', False),
    ('GET', '/api/authors', False),
    ('GET', '/api/tags', False),
    ('GET', '/api/dashboard', False),
    ('GET', '/api/download/status', True),
    ('POST', '/api/tags', True),
    ('DELETE', '/api/tweet/1', True),
    ('POST', '/api/anything/added/later', True),
    ('GET', '/api/download/tasks', True),
    ('GET', '/api/backup/check', True),
    ('GET', '/api/media_integrity/status', True),
    ('GET', '/api/events', True),
    ('GET', '/media/abc', False),
])
def test_requires_admin(method, path, expected):
    assert AccessControl.requires_admin(method, path) is expected


def test_login_throttle():
    now = [0.0]
    throttle = LoginThrottle(max_failures=3, window=100, cooldown=30, clock=lambda: now[0])

    for _ in range(2):
        throttle.record_failure('1.1.1.1')
    assert throttle.retry_after('1.1.1.1') == 0

    throttle.record_failure('1.1.1.1')
    assert throttle.retry_after('1.1.1.1') > 0
    assert throttle.retry_after('2.2.2.2') == 0, '不同 IP 互不影响'

    now[0] = 31
    assert throttle.retry_after('1.1.1.1') == 0


def test_login_throttle_window_and_success_reset():
    now = [0.0]
    throttle = LoginThrottle(max_failures=2, window=10, cooldown=30, clock=lambda: now[0])

    throttle.record_failure('ip')
    now[0] = 11
    throttle.record_failure('ip')
    assert throttle.retry_after('ip') == 0, '窗口外的失败不累计'

    throttle.record_success('ip')
    throttle.record_failure('ip')
    assert throttle.retry_after('ip') == 0


# ---- 接口 ----

@pytest.fixture
def login_server(make_server):
    return make_server(login_enabled=True, login_accounts=normalize_login_accounts(ACCOUNTS), allow_delete=True)


def _login(client, username, password, next_path='/'):
    return client.raw.post('/login', data={'username': username, 'password': password, 'next': next_path})


def test_login_required_for_api_and_pages(login_server, client_for):
    client = client_for(login_server)
    response = client.get('/api/tweets')
    assert response.status_code == 401 and response.get_json()['login_required']
    response = client.get('/')
    assert response.status_code == 302 and '/login' in response.headers['Location']


def test_login_and_logout(login_server, client_for):
    client = client_for(login_server)
    assert _login(client, 'root', 'wrong').status_code == 401
    response = _login(client, 'root', 'pw-admin', '/?view=gallery')
    assert response.status_code == 302 and response.headers['Location'] == '/?view=gallery'
    assert client.get('/api/tweets').status_code == 200
    config = client.get('/api/config').get_json()
    assert config['role'] == 'admin' and config['username'] == 'root'

    client.raw.post('/logout')
    assert client.get('/api/tweets').status_code == 401


def test_login_cooldown_after_repeated_failures(login_server, client_for):
    client = client_for(login_server)
    for _ in range(5):
        assert _login(client, 'root', 'wrong').status_code == 401
    # 冷却期内即使密码正确也拒绝
    assert _login(client, 'root', 'pw-admin').status_code == 429
    # 其他来源不受影响
    assert _login(client_for(login_server, '192.168.1.51'), 'root', 'pw-admin').status_code == 302


def test_deleted_account_session_is_invalid(login_server, client_for):
    client = client_for(login_server)
    _login(client, 'guest', 'pw-guest')
    assert client.get('/api/tweets').status_code == 200

    login_server.access.configure(False, login_enabled=True, login_accounts=normalize_login_accounts(ACCOUNTS[:1]))

    assert client.get('/api/tweets').status_code == 401


def test_role_change_takes_effect_immediately(login_server, client_for):
    client = client_for(login_server)
    _login(client, 'root', 'pw-admin')
    assert client.get('/api/config').get_json()['role'] == 'admin'

    demoted = [{**account, 'role': 'viewer'} for account in login_server.access.login_accounts]
    login_server.access.configure(False, login_enabled=True, login_accounts=demoted)

    assert client.get('/api/config').get_json()['role'] == 'viewer'
    assert client.post('/api/tags', json={'name': 'x'}).status_code == 403


def test_reset_password_invalidates_sessions(login_server, client_for):
    client = client_for(login_server)
    _login(client, 'root', 'pw-admin')
    assert client.get('/api/tweets').status_code == 200

    login_server.access.configure(False, login_enabled=True, login_accounts=normalize_login_accounts([
        {'username': 'root', 'password': 'new-password', 'role': 'admin'}
    ]))

    assert client.get('/api/tweets').status_code == 401


def test_same_name_accounts_keep_their_own_roles(make_server, client_for):
    srv = make_server(login_enabled=True, login_accounts=normalize_login_accounts([
        {'username': 'same', 'password': 'admin-pw', 'role': 'admin'},
        {'username': 'same', 'password': 'viewer-pw', 'role': 'viewer'},
    ]))
    client = client_for(srv)
    _login(client, 'same', 'viewer-pw')
    assert client.get('/api/config').get_json()['role'] == 'viewer'


def test_viewer_does_not_see_host_paths(make_server, client_for, db_pair, records, workdir):
    from tweet_utils import iter_tweet_media

    target = next(r for r in records if list(iter_tweet_media(r)))
    db_pair[0].insert(target)
    srv = make_server(login_enabled=True, login_accounts=normalize_login_accounts(ACCOUNTS))
    (workdir / 'downloads' / next(iter_tweet_media(target)).file_name).write_bytes(b'x' * 4096)
    srv.media_index.refresh()

    admin = client_for(srv)
    _login(admin, 'root', 'pw-admin')
    assert admin.get(f"/api/tweet/{target['id']}").get_json()['media_paths']

    viewer = client_for(srv, '192.168.1.51')
    _login(viewer, 'guest', 'pw-guest')
    assert viewer.get(f"/api/tweet/{target['id']}").get_json()['media_paths'] == []
    assert viewer.get('/api/tweets').get_json()['tweets'][0]['media_paths'] == []


VIEWER_FORBIDDEN = [
    ('post', '/api/restart'),
    ('post', '/api/restart_app'),
    ('post', '/api/refresh_cache'),
    ('post', '/api/download/start'),
    ('post', '/api/download/stop'),
    ('post', '/api/thumbnail/start'),
    ('post', '/api/thumbnail/delete'),
    ('post', '/api/media_integrity/start'),
    ('post', '/api/media_integrity/delete'),
    ('post', '/api/backup/sync'),
    ('post', '/api/backup/cancel'),
    ('post', '/api/tags'),
    ('delete', '/api/tags/1'),
    ('delete', '/api/tweet/1'),
    ('post', '/api/tweet/1/clear_quote'),
    ('post', '/api/tweet/1/tags'),
    ('get', '/api/download/config'),
    ('get', '/api/download/tasks'),
    ('get', '/api/download/status'),
    ('get', '/api/backup/check'),
    ('get', '/api/media_integrity/status'),
    ('get', '/api/thumbnail/status'),
    ('get', '/api/events'),
]


@pytest.mark.parametrize('method, path', VIEWER_FORBIDDEN)
def test_viewer_is_read_only(login_server, client_for, method, path):
    client = client_for(login_server)
    _login(client, 'guest', 'pw-guest')
    response = getattr(client, method)(path)
    assert response.status_code == 403 and response.get_json()['admin_required']


def test_viewer_can_browse(login_server, client_for):
    client = client_for(login_server)
    _login(client, 'guest', 'pw-guest')
    for path in ('/', '/api/tweets', '/api/media', '/api/authors', '/api/tags', '/api/dashboard', '/api/config'):
        assert client.get(path).status_code == 200, path


def test_viewer_does_not_see_delete_or_whitelist(login_server, client_for):
    client = client_for(login_server)
    _login(client, 'guest', 'pw-guest')
    config = client.get('/api/config').get_json()
    assert config['allow_delete'] is False
    assert 'access_whitelist_ips' not in config
    assert client.get('/api/tweets').get_json()['allow_delete'] is False


def test_write_without_csrf_header_is_rejected(make_server, client_for):
    client = client_for(make_server())
    response = client.raw.post('/api/refresh_cache')
    assert response.status_code == 403
    assert client.post('/api/refresh_cache').status_code == 200


def test_anonymous_role_viewer_applies_to_lan_only(make_server, client_for):
    srv = make_server()
    srv.access.configure(False, anonymous_role='viewer')

    assert client_for(srv).post('/api/refresh_cache').status_code == 403
    assert client_for(srv, '127.0.0.1').post('/api/refresh_cache').status_code == 200


def test_anonymous_role_defaults_to_admin(make_server, client_for):
    assert client_for(make_server()).post('/api/refresh_cache').status_code == 200


def test_internal_request_needs_loopback(login_server, client_for):
    headers = {'X-Twegui-Internal-Request': '1'}

    response = client_for(login_server, '127.0.0.1').raw.post('/api/thumbnail/pause', headers=headers)
    assert response.status_code != 401 and response.status_code != 403

    response = client_for(login_server, '192.168.1.50').raw.post('/api/thumbnail/pause', headers=headers)
    assert response.status_code == 401


def test_whitelist(make_server, client_for):
    srv = make_server(whitelist_enabled=True, whitelist_ips=['192.168.1.9'])
    assert client_for(srv, '192.168.1.9').get('/api/tweets').status_code == 200
    assert client_for(srv, '192.168.1.10').get('/api/tweets').status_code == 403
    assert client_for(srv, '127.0.0.1').get('/api/tweets').status_code == 200
    assert client_for(srv, '192.168.1.10').get('/').status_code == 403


def test_manifest_is_public(login_server, client_for):
    response = client_for(login_server).get('/manifest.webmanifest')
    assert response.status_code == 200
    assert response.mimetype == 'application/manifest+json'
    assert response.get_json()['display'] == 'standalone'
