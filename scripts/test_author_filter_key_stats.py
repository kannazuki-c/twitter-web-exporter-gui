# -*- coding: utf-8 -*-
"""
扫描 SQLite（默认 main.sqlite）中全部推文，统计“筛选此作者推文”三种 key 的覆盖能力：
screen_name / name / user_id

说明（按同一作者 = 同一 user_id 分组）：
- 若作者历史上改过 screen_name，则用 screen_name 筛选只能命中其中一部分推文。
- name 可能变化或重复，覆盖也可能分裂。
- user_id 理论上最稳定，若数据完整则应覆盖全部该作者推文。

用法：
  1) 在项目根目录运行（默认读取 ./main.sqlite）：
     .venv/Scripts/python.exe scripts/test_author_filter_key_stats.py

  2) 指定数据库路径：
     .venv/Scripts/python.exe scripts/test_author_filter_key_stats.py path/to/main.sqlite
"""

import json
import os
import sqlite3
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Tuple


# 强制使用 UTF-8 输出，避免终端/采集编码导致乱码
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


def _extract_table_name(conn: sqlite3.Connection) -> str:
    cur = conn.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
    names = {r[0] for r in cur.fetchall()}
    if "tweets" in names:
        return "tweets"
    raise RuntimeError(f"找不到 tweets 表，现有表：{sorted(names)}")


def _load_rows(conn: sqlite3.Connection, table: str) -> Iterable[Tuple[str, str]]:
    cur = conn.cursor()
    cur.execute(f"SELECT id, raw_data FROM {table} ORDER BY doc_id ASC")
    while True:
        rows = cur.fetchmany(500)
        if not rows:
            break
        for row in rows:
            yield row[0], row[1]


def _to_str(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    return str(v)


@dataclass
class AuthorStats:
    user_id: str
    total: int = 0
    screen_name_counts: Counter = None
    name_counts: Counter = None

    def __post_init__(self):
        if self.screen_name_counts is None:
            self.screen_name_counts = Counter()
        if self.name_counts is None:
            self.name_counts = Counter()


def main() -> int:
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    default_db_path = os.path.join(repo_root, "main.sqlite")
    db_path = os.path.abspath(sys.argv[1]) if len(sys.argv) >= 2 else default_db_path

    if not os.path.exists(db_path):
        print(f"错误：找不到数据库文件：{db_path}")
        return 2

    # 直接 import 顶层函数
    src_dir = os.path.join(repo_root, "src")
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)
    from tweet_utils import extract_author_fields  # noqa: E402

    conn = sqlite3.connect(db_path)
    try:
        table = _extract_table_name(conn)

        authors: Dict[str, AuthorStats] = {}
        total_tweets = 0
        json_error = 0
        missing_user_id = 0

        # 统计：挑一条推文点击“筛选此作者”（用该推文的 key 值），能命中多少条“同一作者”的推文
        # 这里按作者（user_id）内部分裂来计算期望值：
        # E = sum(count(value)^2) / total
        # user_id 期望值 = total（作者内不分裂）
        expected_sum_screen_name = 0.0
        expected_sum_name = 0.0
        expected_sum_user_id = 0.0

        for tweet_id, raw_data in _load_rows(conn, table):
            total_tweets += 1
            try:
                tweet = json.loads(raw_data) if raw_data else {}
            except Exception:
                json_error += 1
                continue

            author = extract_author_fields(tweet)
            user_id = _to_str(author.get("user_id"))
            if not user_id:
                missing_user_id += 1
                # 这里无法归类作者，只能跳过
                continue

            screen_name = _to_str(author.get("screen_name"))
            name = _to_str(author.get("name"))

            st = authors.get(user_id)
            if st is None:
                st = AuthorStats(user_id=user_id)
                authors[user_id] = st
            st.total += 1
            st.screen_name_counts[screen_name] += 1
            st.name_counts[name] += 1

        # 聚合统计
        author_count = len(authors)
        authors_screen_name_unique_1 = 0
        authors_name_unique_1 = 0

        # 覆盖率：对每个作者，用该 key 的“最常见值”去筛选，能覆盖多少（模拟你从该作者推文里随便点一次筛选，
        # 极端情况下如果你总是点到最常见的那个值，就能达到 best）
        best_cover_sum_screen_name = 0
        best_cover_sum_name = 0
        best_cover_sum_user_id = 0

        # 另外输出一些分裂最严重的作者（方便你直观看 screen_name/name 变化）
        worst_screen_name: List[Tuple[int, int, str]] = []  # (distinct, total, user_id)
        worst_name: List[Tuple[int, int, str]] = []

        for user_id, st in authors.items():
            total = st.total
            if total <= 0:
                continue

            distinct_sn = len(st.screen_name_counts)
            distinct_nm = len(st.name_counts)
            if distinct_sn == 1:
                authors_screen_name_unique_1 += 1
            if distinct_nm == 1:
                authors_name_unique_1 += 1

            # best 覆盖
            best_sn = st.screen_name_counts.most_common(1)[0][1] if st.screen_name_counts else 0
            best_nm = st.name_counts.most_common(1)[0][1] if st.name_counts else 0
            best_cover_sum_screen_name += best_sn
            best_cover_sum_name += best_nm
            best_cover_sum_user_id += total

            # 期望命中（按作者内随机点一条推文的 key 值）
            expected_sum_screen_name += sum(c * c for c in st.screen_name_counts.values()) / total
            expected_sum_name += sum(c * c for c in st.name_counts.values()) / total
            expected_sum_user_id += total  # 恒等

            if distinct_sn > 1:
                worst_screen_name.append((distinct_sn, total, user_id))
            if distinct_nm > 1:
                worst_name.append((distinct_nm, total, user_id))

        worst_screen_name.sort(reverse=True)
        worst_name.sort(reverse=True)

        # 输出
        print(f"数据库：{db_path}")
        print(f"总推文：{total_tweets}")
        print(f"JSON 解析失败：{json_error}")
        print(f"可归类作者（按 user_id）：{author_count}")
        print(f"user_id 为空导致无法归类的推文数：{missing_user_id}")
        print("")

        # 作者级：不分裂比例
        if author_count > 0:
            print("作者级（同一作者=同一 user_id）不分裂比例：")
            print(f"- screen_name 不变作者数：{authors_screen_name_unique_1} / {author_count} （{authors_screen_name_unique_1 / author_count:.2%}）")
            print(f"- name 不变作者数：{authors_name_unique_1} / {author_count} （{authors_name_unique_1 / author_count:.2%}）")
            print(f"- user_id 不变作者数：{author_count} / {author_count} （100.00%）")
            print("")

        # 覆盖：best（每作者取最常见值）
        if author_count > 0:
            print("覆盖能力（每个作者用该 key 的“最常见值”去筛选，覆盖其推文数的总和）：")
            print(f"- screen_name：{best_cover_sum_screen_name} / {best_cover_sum_user_id} （{best_cover_sum_screen_name / best_cover_sum_user_id:.2%}）")
            print(f"- name：{best_cover_sum_name} / {best_cover_sum_user_id} （{best_cover_sum_name / best_cover_sum_user_id:.2%}）")
            print(f"- user_id：{best_cover_sum_user_id} / {best_cover_sum_user_id} （100.00%）")
            print("")

        # 覆盖：expected（随机点一条推文的 key 值）
        if author_count > 0:
            avg_expected_sn = expected_sum_screen_name / author_count
            avg_expected_nm = expected_sum_name / author_count
            avg_expected_uid = expected_sum_user_id / author_count
            print("覆盖能力（作者内随机点一条推文，用其 key 值筛选，期望命中条数；取作者平均）：")
            print(f"- screen_name：{avg_expected_sn:.2f}")
            print(f"- name：{avg_expected_nm:.2f}")
            print(f"- user_id：{avg_expected_uid:.2f}")
            print("")

        # 列出分裂最严重的若干作者（只输出 user_id，避免引入更多展示字段）
        top_n = 15
        if worst_screen_name:
            print(f"screen_name 变化最明显的作者（最多{top_n}条）：")
            for distinct, total, uid in worst_screen_name[:top_n]:
                print(f"- user_id={uid}：screen_name 不同值={distinct}，推文数={total}")
            print("")

        if worst_name:
            print(f"name 变化最明显的作者（最多{top_n}条）：")
            for distinct, total, uid in worst_name[:top_n]:
                print(f"- user_id={uid}：name 不同值={distinct}，推文数={total}")
            print("")

        # 结论提示（按覆盖率）
        print("结论：")
        print("- 若目标是“尽可能完整地命中同一作者的全部推文”，优先使用 user_id。")
        print("- screen_name 次之（账号改名会分裂）。name 最不稳定（更容易分裂/重名）。")

        if json_error > 0:
            return 1
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())

