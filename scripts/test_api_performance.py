# -*- coding: utf-8 -*-
"""
webserver 只读 API 性能测试
测试 /api/tweets、/api/media、/api/config 等读取接口的响应时间。
不调用任何删除/修改接口，不会破坏数据库数据。

用法（在项目根目录运行）：
  .venv/Scripts/python.exe scripts/test_api_performance.py

  或指定数据库路径：
  .venv/Scripts/python.exe scripts/test_api_performance.py path/to/main.sqlite
"""

import os
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

# 项目根目录
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC_DIR = os.path.join(REPO_ROOT, "src")
# 确保能同时 import database/webserver 和 src.utils
for p in (REPO_ROOT, SRC_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

os.chdir(SRC_DIR)

from database import TweetDatabase
from webserver import WebServer


def measure(client, method: str, path: str, **kwargs) -> tuple[float, int]:
    """
    请求接口并测量响应时间（秒）和状态码
    """
    start = time.perf_counter()
    resp = client.open(path=path, method=method, **kwargs)
    elapsed = time.perf_counter() - start
    return elapsed, resp.status_code


def run_tests(db_path: str, media_path: str = None) -> None:
    if not os.path.exists(db_path):
        print(f"错误：数据库文件不存在: {db_path}")
        print("提示：将 main.sqlite 或 tweets.sqlite 放到项目根目录，或传入完整路径。")
        sys.exit(2)

    db = TweetDatabase(db_path)
    media_path = media_path or REPO_ROOT
    server = WebServer(db=db, media_path=media_path, allow_delete=False)
    client = server.app.test_client()

    # 先获取一条推文 id，用于 /api/tweet/<id> 和 /api/tweet/<id>/locate
    sample_tweet_id = None
    resp = client.get("/api/tweets?page=1&per_page=1")
    if resp.status_code == 200:
        data = resp.get_json()
        tweets = data.get("tweets", [])
        if tweets:
            sample_tweet_id = tweets[0].get("id")

    results: list[tuple[str, float, int]] = []

    # 1. /api/tweets 基础分页
    t, code = measure(client, "GET", "/api/tweets?page=1&per_page=10")
    results.append(("/api/tweets?page=1&per_page=10", t, code))

    # 2. /api/tweets 较大分页
    t, code = measure(client, "GET", "/api/tweets?page=1&per_page=50")
    results.append(("/api/tweets?page=1&per_page=50", t, code))

    # 3. /api/tweets 第二页
    t, code = measure(client, "GET", "/api/tweets?page=2&per_page=10")
    results.append(("/api/tweets?page=2&per_page=10", t, code))

    # 4. /api/media 基础分页
    t, code = measure(client, "GET", "/api/media?page=1&per_page=50")
    results.append(("/api/media?page=1&per_page=50", t, code))

    # 5. /api/media 大分页
    t, code = measure(client, "GET", "/api/media?page=1&per_page=200")
    results.append(("/api/media?page=1&per_page=200", t, code))

    # 6. /api/config
    t, code = measure(client, "GET", "/api/config")
    results.append(("/api/config", t, code))

    # 7. /api/tweet/<tweet_id>（有推文时）
    if sample_tweet_id:
        t, code = measure(client, "GET", f"/api/tweet/{sample_tweet_id}")
        results.append((f"/api/tweet/{sample_tweet_id}", t, code))

        # 8. /api/tweet/<tweet_id>/locate
        t, code = measure(client, "GET", f"/api/tweet/{sample_tweet_id}/locate?per_page=10")
        results.append((f"/api/tweet/{sample_tweet_id}/locate", t, code))
    else:
        print("提示：数据库为空或无推文，跳过 /api/tweet/<id> 和 /api/tweet/<id>/locate 测试")

    # 9. /api/download/status（只读）
    t, code = measure(client, "GET", "/api/download/status")
    results.append(("/api/download/status", t, code))

    # 10. /api/download/config（只读）
    t, code = measure(client, "GET", "/api/download/config")
    results.append(("/api/download/config", t, code))

    # 11. /api/download/tasks（只读）
    t, code = measure(client, "GET", "/api/download/tasks")
    results.append(("/api/download/tasks", t, code))

    # 15. /api/backup/check（只读）
    t, code = measure(client, "GET", "/api/backup/check")
    results.append(("/api/backup/check", t, code))

    # 16. /api/backup/progress（只读）
    t, code = measure(client, "GET", "/api/backup/progress")
    results.append(("/api/backup/progress", t, code))

    # 打印结果
    print("=" * 70)
    print("webserver 只读 API 性能测试")
    print("=" * 70)
    print(f"数据库: {db_path}")
    print("-" * 70)
    print(f"{'接口':<50} {'响应时间(ms)':<14} {'状态码'}")
    print("-" * 70)

    total_ms = 0.0
    for path, elapsed, status in results:
        ms = elapsed * 1000
        total_ms += ms
        # 路径过长时截断显示
        display_path = path if len(path) <= 48 else path[:45] + "..."
        print(f"{display_path:<50} {ms:>10.2f} ms   {status}")

    print("-" * 70)
    print(f"{'总计':<50} {total_ms:>10.2f} ms")
    print("=" * 70)


def main() -> int:
    if len(sys.argv) >= 2:
        db_path = os.path.abspath(sys.argv[1])
    else:
        # 优先使用 main.sqlite，其次 tweets.sqlite
        for name in ("main.sqlite", "tweets.sqlite"):
            p = os.path.join(REPO_ROOT, name)
            if os.path.exists(p):
                db_path = p
                break
        else:
            db_path = os.path.join(REPO_ROOT, "main.sqlite")
            print(f"提示：未找到 main.sqlite 或 tweets.sqlite，将使用: {db_path}")
            print("若文件不存在，测试将退出。")

    run_tests(db_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
