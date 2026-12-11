"""开发预览：不启动桌面窗口，用 tests/fixtures 的数据在临时目录里跑 Web 服务。

    .venv\\Scripts\\python.exe scripts\\dev_web.py [--port 5099] [--root 源码目录] [--viewer]

不会读写 src/ 下的真实数据库和配置。--root 可以指向用 git worktree 检出的旧版本，方便对比。
--viewer 开启登录，并创建 admin/admin 和 guest/guest 两个账户。
"""
import argparse
import copy
import glob
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_records():
    records, seen = [], set()
    for path in sorted(glob.glob(os.path.join(HERE, 'tests', 'fixtures', '*.json'))):
        data = json.load(open(path, encoding='utf-8'))
        for record in (data if isinstance(data, list) else []):
            if record.get('id') and record['id'] not in seen:
                seen.add(record['id'])
                records.append(record)

    # 克隆一些数据，让翻页和搜索有东西可看
    rows = list(records)
    for i in range(1, 8):
        for record in records:
            clone = copy.deepcopy(record)
            clone['id'] = f"{record['id']}{i:02d}"
            rows.append(clone)
    return rows


def write_placeholder_images(tasks, directory):
    from PySide6.QtGui import QColor, QImage

    os.makedirs(directory, exist_ok=True)
    for index, task in enumerate(tasks):
        if task['file_type'] != 'photo':
            continue
        image = QImage(640, 480 + (index % 3) * 120, QImage.Format_RGB32)
        image.fill(QColor.fromHsv((index * 47) % 360, 120, 200))
        image.save(os.path.join(directory, task['file_name']), 'JPG')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=5099)
    parser.add_argument('--root', default=HERE)
    parser.add_argument('--viewer', action='store_true')
    args = parser.parse_args()

    root = os.path.abspath(args.root)
    sys.path.insert(0, root)
    sys.path.insert(0, os.path.join(root, 'src'))
    os.chdir(tempfile.mkdtemp(prefix='twegui_dev_'))

    from database import TweetDatabase
    import webserver

    db = TweetDatabase('tweets.sqlite')
    deleted_db = TweetDatabase('deleted.sqlite')
    db.insert_multiple(load_records())
    media_dir = os.path.abspath('downloads')
    os.makedirs(media_dir)

    options = {}
    if args.viewer:
        options = {'login_enabled': True, 'login_accounts': [
            {'username': 'admin', 'password': 'admin', 'role': 'admin'},
            {'username': 'guest', 'password': 'guest', 'role': 'viewer'},
        ]}

    server = webserver.WebServer(db, media_dir, port=args.port, deleted_db=deleted_db, allow_delete=True, **options)

    client = server.app.test_client()
    tasks = client.get('/api/download/tasks', environ_base={'REMOTE_ADDR': '127.0.0.1'},
                       headers={'X-Twegui-Internal-Request': '1'}).get_json()
    # 留几张不下载，这样“未下载”相关的界面也能看到
    write_placeholder_images(tasks['photo_tasks'][:-2], os.path.join(media_dir, '2026.G1', '图'))

    server.bind()
    print(f'http://127.0.0.1:{args.port}  工作目录 {os.getcwd()}', flush=True)
    server.run()


if __name__ == '__main__':
    main()
