# -*- coding: utf-8 -*-
"""
扫描 SQLite（默认 main.sqlite）中全部推文，验证作者信息可从 raw_data 中被提取，
且不会出现 None（等价于 JSON 的 null）。

用法：
  1) 在项目根目录运行（默认读取 ./main.sqlite）：
     .venv/Scripts/python.exe scripts/test_author_extraction.py

  2) 指定数据库路径：
     .venv/Scripts/python.exe scripts/test_author_extraction.py path/to/main.sqlite
"""

import json
import os
import sqlite3
import sys
from typing import Any, Dict, Tuple


# 强制使用 UTF-8 输出，避免终端/采集编码导致乱码
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


def _is_nullish(v: Any) -> bool:
    return v is None


def _is_empty_string(v: Any) -> bool:
    return isinstance(v, str) and v == ""


def _extract_table_name(conn: sqlite3.Connection) -> str:
    # 兼容可能的表名变更：优先 tweets
    cur = conn.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
    names = {r[0] for r in cur.fetchall()}
    if "tweets" in names:
        return "tweets"
    raise RuntimeError(f"找不到 tweets 表，现有表：{sorted(names)}")


def _load_rows(conn: sqlite3.Connection, table: str):
    cur = conn.cursor()
    # 只需要 id 和 raw_data
    cur.execute(f"SELECT id, raw_data FROM {table} ORDER BY doc_id ASC")
    while True:
        rows = cur.fetchmany(500)
        if not rows:
            break
        for row in rows:
            yield row[0], row[1]


def main() -> int:
    # 允许从任意工作目录运行
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    default_db_path = os.path.join(repo_root, "main.sqlite")
    db_path = os.path.abspath(sys.argv[1]) if len(sys.argv) >= 2 else default_db_path

    if not os.path.exists(db_path):
        print(f"错误：找不到数据库文件：{db_path}")
        print("提示：你可以把 main.sqlite 放到项目根目录，或者在命令行传入完整路径。")
        return 2

    # 直接 import 顶层函数
    src_dir = os.path.join(repo_root, "src")
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)
    from tweet_utils import extract_author_fields  # noqa: E402

    conn = sqlite3.connect(db_path)
    try:
        table = _extract_table_name(conn)

        total = 0
        json_error = 0
        none_fail = 0
        empty_warn = 0

        # 记录少量样例，方便定位
        none_samples = []
        empty_samples = []
        json_samples = []

        must_keys = ("name", "screen_name", "profile_image_url", "user_id")

        for tweet_id, raw_data in _load_rows(conn, table):
            total += 1
            try:
                tweet = json.loads(raw_data) if raw_data else {}
            except Exception as e:
                json_error += 1
                if len(json_samples) < 10:
                    json_samples.append((tweet_id, str(e)))
                continue

            author = extract_author_fields(tweet)

            # 要求：不能出现 None（JSON 的 null）
            has_none = False
            none_fields = []
            for k in must_keys:
                if k not in author or _is_nullish(author.get(k)):
                    has_none = True
                    none_fields.append(k)
            if has_none:
                none_fail += 1
                if len(none_samples) < 20:
                    none_samples.append((tweet_id, none_fields))
                continue

            # 非硬性失败：空字符串统计（方便你评估是否需要更强的补全）
            empty_fields = [k for k in must_keys if _is_empty_string(author.get(k))]
            if empty_fields:
                empty_warn += 1
                if len(empty_samples) < 20:
                    empty_samples.append((tweet_id, empty_fields))

        print(f"数据库：{db_path}")
        print(f"总推文：{total}")
        print(f"JSON 解析失败：{json_error}")
        print(f"作者字段出现 None 的推文数：{none_fail}")
        print(f"作者字段为空字符串（非失败，仅统计）推文数：{empty_warn}")

        if json_samples:
            print("\nJSON 解析失败样例（最多10条）：")
            for tid, err in json_samples:
                print(f"- {tid}: {err}")

        if none_samples:
            print("\n作者字段出现 None 样例（最多20条）：")
            for tid, fields in none_samples:
                print(f"- {tid}: {fields}")

        if empty_samples:
            print("\n作者字段为空字符串样例（最多20条）：")
            for tid, fields in empty_samples:
                print(f"- {tid}: {fields}")

        if json_error > 0 or none_fail > 0:
            return 1
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())

