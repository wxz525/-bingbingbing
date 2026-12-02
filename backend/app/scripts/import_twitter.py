"""Twitter 科技舆情数据导入入口。

用法（在 backend 目录下执行）：
    .venv\\Scripts\\python.exe -m app.scripts.import_twitter --db <临时数据库路径>

数据库路径必须显式提供，不允许默认指向 data/.news-index/news.db。
"""
from __future__ import annotations

import argparse
from pathlib import Path

from app.twitter_repository import TwitterRepository

# 默认原始 CSV：backend/app/scripts -> backend -> 项目根 -> data
_DEFAULT_CSV = Path(__file__).resolve().parents[3] / "data" / "科技.csv"


def _is_news_index_db(db_path: Path) -> bool:
    resolved = db_path.resolve()
    return resolved.name == "news.db" and resolved.parent.name == ".news-index"


def main() -> int:
    parser = argparse.ArgumentParser(description="导入 Twitter 科技舆情数据到 SQLite")
    parser.add_argument("--db", required=True, help="目标 SQLite 数据库路径（必须显式提供）")
    parser.add_argument("--csv", default=str(_DEFAULT_CSV), help="科技.csv 路径")
    args = parser.parse_args()

    db_path = Path(args.db)
    if _is_news_index_db(db_path):
        print(f"拒绝写入现有新闻索引库：{db_path}")
        return 1

    repository = TwitterRepository(db_path)
    repository.init_schema()
    stats = repository.import_csv(args.csv)

    print("========== Twitter 导入结果 ==========")
    print(f"数据库          : {db_path}")
    print(f"CSV             : {stats['source']}")
    print(f"原始 CSV 行数   : {stats['total_rows']}")
    print(f"成功写入(新增)  : {stats['inserted']}")
    print(f"更新(已存在)    : {stats['updated']}")
    print(f"跳过(无效ID)    : {stats['skipped']}")
    print(f"无效 tweet_id   : {stats['invalid_tweet_id']}")
    print(f"正文空值        : {stats['text_empty']}")
    print(f"CSV内重复tweet_id: {stats['csv_duplicate_tweet_id']}")
    print(f"is_quote与type不一致: {stats['is_quote_mismatch']}")
    print(f"耗时(秒)        : {stats['elapsed_seconds']}")

    print("\n时间字段解析失败数量：")
    for field, n in sorted(stats["time_fail"].items()):
        print(f"  {field}: {n}")

    print("\n互动计数（空值/非法/负数）：")
    for field in ("like_count", "reply_count", "retweet_count", "quote_count", "view_count", "bookmark_count"):
        c = stats["count_stats"].get(field, {})
        print(f"  {field}: 空={c.get('empty',0)} 非法={c.get('invalid',0)} 负数={c.get('negative',0)}")

    print("\n布尔字段异常数量：")
    for field, n in sorted(stats["bool_invalid"].items()):
        print(f"  {field}: {n}")

    print("\n引用 JSON：")
    q = stats["quoted"]
    print(f"  非空={q.get('parsed',0)+q.get('no_id',0)+q.get('fail',0)} "
          f"解析成功={q.get('parsed',0)+q.get('no_id',0)} 失败={q.get('fail',0)} "
          f"quoted_tweet_id提取={q.get('parsed',0)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
