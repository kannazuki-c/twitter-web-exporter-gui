"""公共夹具。所有测试都在临时目录里运行，不会碰到 src/ 下的真实数据库和配置。"""
import glob
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(ROOT, 'tests', 'fixtures')
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'src'))


def _load_records():
    records, seen = [], set()
    for path in sorted(glob.glob(os.path.join(FIXTURES, '*.json'))):
        data = json.load(open(path, encoding='utf-8'))
        for record in (data if isinstance(data, list) else []):
            if record.get('id') and record['id'] not in seen:
                seen.add(record['id'])
                records.append(record)
    return records


@pytest.fixture(scope='session')
def records():
    """测试数据里全部不重复的推文"""
    return _load_records()


@pytest.fixture(autouse=True)
def workdir(tmp_path, monkeypatch):
    """配置文件、日志、数据库都以当前工作目录为准，所以每个测试换到自己的临时目录"""
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def db_pair(workdir):
    from database import TweetDatabase

    db = TweetDatabase('tweets.sqlite')
    deleted_db = TweetDatabase('deleted.sqlite')
    yield db, deleted_db
    db.close()
    deleted_db.close()


@pytest.fixture
def make_server(db_pair, workdir):
    """创建 WebServer；测试结束时关闭后台线程"""
    import webserver

    db, deleted_db = db_pair
    media_dir = workdir / 'downloads'
    media_dir.mkdir()
    servers = []

    def create(**kwargs):
        srv = webserver.WebServer(db, str(media_dir), port=0, deleted_db=deleted_db, **kwargs)
        servers.append(srv)
        return srv

    yield create
    for srv in servers:
        srv.shutdown()


class ApiClient:
    """带 CSRF 请求头的测试客户端，模拟前端的 fetch"""

    def __init__(self, flask_client):
        self.raw = flask_client

    def get(self, *args, **kwargs):
        return self.raw.get(*args, **kwargs)

    def post(self, path, **kwargs):
        return self.raw.post(path, headers={'X-Requested-With': 'twegui'}, **kwargs)

    def put(self, path, **kwargs):
        return self.raw.put(path, headers={'X-Requested-With': 'twegui'}, **kwargs)

    def delete(self, path, **kwargs):
        return self.raw.delete(path, headers={'X-Requested-With': 'twegui'}, **kwargs)


@pytest.fixture
def client_for():
    def create(srv, remote_addr='192.168.1.50'):
        flask_client = srv.app.test_client()
        flask_client.environ_base['REMOTE_ADDR'] = remote_addr
        return ApiClient(flask_client)

    return create
