"""Twitter 科技舆情数据接入 Repository。

基于 SQLite 单表存储推文（twitter_posts），保留 CSV 全部 32 个原始字段对应的信息，
标识符统一用 TEXT 避免精度丢失，时间统一为无时区的 YYYY-MM-DD HH:MM:SS，
嵌套引用 JSON 保留原文并提取 quoted_tweet_id，采用 tweet_id 主键实现幂等导入。
"""
from __future__ import annotations

import json
import sqlite3
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterator

from app.data_cleaning import parse_datetime, safe_int

_BATCH_SIZE = 2000

# 标识符字段：统一按 TEXT 处理，不经 float 转换
_ID_FIELDS = (
    "tweet_id",
    "twitter_user_id",
    "conversation_id",
    "in_reply_to_tweet_id",
    "in_reply_to_user_id",
    "history_job_id",
    "last_snapshot_job_id",
)

_TIME_FIELDS = (
    "created_at_twitter",
    "first_collected_at",
    "last_snapshot_at",
    "created_at",
    "updated_at",
)

_COUNT_FIELDS = (
    "like_count",
    "reply_count",
    "retweet_count",
    "quote_count",
    "view_count",
    "bookmark_count",
)

_BOOL_FIELDS = ("is_reply", "is_retweet", "is_quote")

_TEXT_FIELDS = (
    "user_name",
    "author_display_name",
    "url",
    "tweet_type",
    "lang",
    "source",
    "origin",
)

_COLUMNS = (
    "source_row_id",
    "tweet_id",
    "twitter_user_id",
    "user_name",
    "author_display_name",
    "url",
    "text",
    "tweet_type",
    "lang",
    "source",
    "origin",
    "is_reply",
    "is_retweet",
    "is_quote",
    "conversation_id",
    "in_reply_to_tweet_id",
    "in_reply_to_user_id",
    "retweeted_tweet_raw",
    "quoted_tweet_raw",
    "quoted_tweet_id",
    "created_at_twitter",
    "first_collected_at",
    "last_snapshot_at",
    "created_at",
    "updated_at",
    "like_count",
    "reply_count",
    "retweet_count",
    "quote_count",
    "view_count",
    "bookmark_count",
    "history_job_id",
    "last_snapshot_job_id",
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS twitter_posts (
    source_row_id        INTEGER,
    tweet_id             TEXT PRIMARY KEY,
    twitter_user_id      TEXT,
    user_name            TEXT,
    author_display_name  TEXT,
    url                  TEXT,
    text                 TEXT NOT NULL,
    tweet_type           TEXT,
    lang                 TEXT,
    source               TEXT,
    origin               TEXT,
    is_reply             INTEGER,
    is_retweet           INTEGER,
    is_quote             INTEGER,
    conversation_id      TEXT,
    in_reply_to_tweet_id TEXT,
    in_reply_to_user_id  TEXT,
    retweeted_tweet_raw  TEXT,
    quoted_tweet_raw     TEXT,
    quoted_tweet_id      TEXT,
    created_at_twitter   TEXT,
    first_collected_at   TEXT,
    last_snapshot_at     TEXT,
    created_at           TEXT,
    updated_at           TEXT,
    like_count           INTEGER,
    reply_count          INTEGER,
    retweet_count        INTEGER,
    quote_count          INTEGER,
    view_count           INTEGER,
    bookmark_count       INTEGER,
    history_job_id       TEXT,
    last_snapshot_job_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_twitter_created_at ON twitter_posts(created_at_twitter);
CREATE INDEX IF NOT EXISTS idx_twitter_user_id ON twitter_posts(twitter_user_id);
CREATE INDEX IF NOT EXISTS idx_twitter_lang ON twitter_posts(lang);
CREATE INDEX IF NOT EXISTS idx_twitter_type ON twitter_posts(tweet_type);
"""

_UPDATE_SET = ", ".join(f"{col} = excluded.{col}" for col in _COLUMNS if col != "tweet_id")
_UPSERT = (
    f"INSERT INTO twitter_posts ({', '.join(_COLUMNS)}) "
    f"VALUES ({', '.join('?' for _ in _COLUMNS)}) "
    f"ON CONFLICT(tweet_id) DO UPDATE SET {_UPDATE_SET}"
)


class TwitterRepository:
    """Twitter 推文的 SQLite 读写。"""

    def __init__(self, db_path: str | Path) -> None:
        self._db_path = str(db_path)

    # ------------------------------------------------------------------ #
    # 连接 / 建表
    # ------------------------------------------------------------------ #
    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._db_path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def init_schema(self) -> None:
        with self._connect() as connection:
            connection.executescript(_SCHEMA)

    # ------------------------------------------------------------------ #
    # 字段清洗（静态，便于单测）
    # ------------------------------------------------------------------ #
    @staticmethod
    def _to_text(value: Any) -> str | None:
        if value is None:
            return None
        text = str(value)
        return text if text.strip() != "" else None

    @staticmethod
    def _normalize_datetime(value: Any) -> tuple[str | None, bool]:
        """返回 (YYYY-MM-DD HH:MM:SS 或 None, 是否成功)。空值视为成功返回 None。"""
        if value is None or (isinstance(value, str) and value.strip() == ""):
            return None, True
        parsed = parse_datetime(value)
        if parsed is None:
            return None, False
        return parsed.strftime("%Y-%m-%d %H:%M:%S"), True

    @staticmethod
    def _normalize_count(value: Any) -> tuple[int | None, str]:
        """返回 (计数或 None, 分类: numeric/empty/invalid/negative)。"""
        if value is None or (isinstance(value, str) and value.strip() == ""):
            return None, "empty"
        text = str(value).strip()
        try:
            number = int(text)
        except ValueError:
            try:
                f = float(text)
                if f.is_integer():
                    number = int(f)
                else:
                    return None, "invalid"
            except ValueError:
                return None, "invalid"
        if number < 0:
            return None, "negative"
        return number, "numeric"

    @staticmethod
    def _normalize_bool(value: Any) -> tuple[int | None, str]:
        """返回 (0/1 或 None, 分类: numeric/empty/invalid)。"""
        if value is None or (isinstance(value, str) and value.strip() == ""):
            return None, "empty"
        text = str(value).strip()
        if text == "0":
            return 0, "numeric"
        if text == "1":
            return 1, "numeric"
        return None, "invalid"

    @staticmethod
    def _extract_quoted_tweet_id(raw: Any) -> tuple[str | None, str]:
        """从 quoted_tweet_raw 提取 id，返回 (quoted_tweet_id 或 None, 分类)。"""
        if raw is None or (isinstance(raw, str) and raw.strip() == ""):
            return None, "empty"
        try:
            obj = json.loads(str(raw))
        except (json.JSONDecodeError, TypeError):
            return None, "fail"
        qid = obj.get("id")
        if qid is None:
            return None, "no_id"
        return str(qid), "parsed"

    # ------------------------------------------------------------------ #
    # 单行清洗
    # ------------------------------------------------------------------ #
    def _clean_row(self, row: dict) -> tuple[dict | None, dict]:
        """清洗单行，返回 (记录 dict 或 None, 行级统计)。tweet_id 为空返回 (None, stats)。"""
        stats: dict[str, Any] = {
            "tweet_id_empty": False,
            "text_empty": False,
            "time_fail": [],
            "count_empty": [],
            "count_invalid": [],
            "count_negative": [],
            "bool_invalid": [],
            "quoted": "empty",
            "is_quote_mismatch": False,
        }

        tweet_id = self._to_text(row.get("tweet_id"))
        if tweet_id is None:
            stats["tweet_id_empty"] = True
            return None, stats

        text = row.get("text")
        text = "" if text is None else str(text)
        if text == "":
            stats["text_empty"] = True

        record = {"tweet_id": tweet_id}

        # 标识符（TEXT，保持精度）
        for field in _ID_FIELDS:
            if field == "tweet_id":
                continue
            record[field] = self._to_text(row.get(field))

        # 文本字段
        for field in _TEXT_FIELDS:
            record[field] = self._to_text(row.get(field))

        record["text"] = text
        record["source_row_id"] = safe_int(row.get("id"))
        record["retweeted_tweet_raw"] = self._to_text(row.get("retweeted_tweet_raw"))

        # 引用 JSON
        quoted_raw = self._to_text(row.get("quoted_tweet_raw"))
        record["quoted_tweet_raw"] = quoted_raw
        quoted_id, quoted_cat = self._extract_quoted_tweet_id(quoted_raw)
        record["quoted_tweet_id"] = quoted_id
        stats["quoted"] = quoted_cat

        # 时间字段
        for field in _TIME_FIELDS:
            value, ok = self._normalize_datetime(row.get(field))
            record[field] = value
            if not ok:
                stats["time_fail"].append(field)

        # 互动计数
        for field in _COUNT_FIELDS:
            value, cat = self._normalize_count(row.get(field))
            record[field] = value
            if cat == "empty":
                stats["count_empty"].append(field)
            elif cat == "invalid":
                stats["count_invalid"].append(field)
            elif cat == "negative":
                stats["count_negative"].append(field)

        # 布尔字段
        for field in _BOOL_FIELDS:
            value, cat = self._normalize_bool(row.get(field))
            record[field] = value
            if cat == "invalid":
                stats["bool_invalid"].append(field)

        # is_quote 与 tweet_type 不一致
        if record["is_quote"] == 1 and record.get("tweet_type") != "quote":
            stats["is_quote_mismatch"] = True

        return record, stats

    # ------------------------------------------------------------------ #
    # 导入
    # ------------------------------------------------------------------ #
    def import_csv(self, csv_path: str | Path) -> dict[str, Any]:
        def gen() -> Iterator[dict]:
            import csv

            with open(csv_path, encoding="utf-8-sig", newline="") as handle:
                yield from csv.DictReader(handle)

        return self._import(gen(), source=str(csv_path))

    def import_rows(self, rows: list[dict]) -> dict[str, Any]:
        return self._import(iter(rows), source="<rows>")

    def _import(self, row_iter: Iterator[dict], source: str) -> dict[str, Any]:
        started = time.perf_counter()

        total = 0
        processed = 0
        invalid_tweet_id = 0
        text_empty = 0
        time_fail: dict[str, int] = defaultdict(int)
        count_stats: dict[str, Counter] = {f: Counter() for f in _COUNT_FIELDS}
        bool_invalid: dict[str, int] = defaultdict(int)
        quoted = Counter()
        csv_duplicate_tweet_id = 0
        is_quote_mismatch = 0
        seen_tweet_ids: set[str] = set()

        before = self._count()
        with self._connect() as connection:
            batch: list[dict] = []
            for row in row_iter:
                total += 1
                record, stats = self._clean_row(row)
                if record is None:
                    invalid_tweet_id += 1
                    continue
                processed += 1

                if record["tweet_id"] in seen_tweet_ids:
                    csv_duplicate_tweet_id += 1
                seen_tweet_ids.add(record["tweet_id"])

                if stats["text_empty"]:
                    text_empty += 1
                for field in stats["time_fail"]:
                    time_fail[field] += 1
                for field in stats["count_empty"]:
                    count_stats[field]["empty"] += 1
                for field in stats["count_invalid"]:
                    count_stats[field]["invalid"] += 1
                for field in stats["count_negative"]:
                    count_stats[field]["negative"] += 1
                for field in stats["bool_invalid"]:
                    bool_invalid[field] += 1
                quoted[stats["quoted"]] += 1
                if stats["is_quote_mismatch"]:
                    is_quote_mismatch += 1

                batch.append(record)
                if len(batch) >= _BATCH_SIZE:
                    connection.executemany(_UPSERT, [self._to_tuple(r) for r in batch])
                    batch.clear()
            if batch:
                connection.executemany(_UPSERT, [self._to_tuple(r) for r in batch])

        after = self._count()
        inserted = after - before
        updated = processed - inserted

        return {
            "source": source,
            "total_rows": total,
            "processed": processed,
            "inserted": inserted,
            "updated": updated,
            "skipped": invalid_tweet_id,
            "invalid_tweet_id": invalid_tweet_id,
            "text_empty": text_empty,
            "time_fail": dict(time_fail),
            "count_stats": {f: dict(c) for f, c in count_stats.items()},
            "bool_invalid": dict(bool_invalid),
            "quoted": dict(quoted),
            "csv_duplicate_tweet_id": csv_duplicate_tweet_id,
            "is_quote_mismatch": is_quote_mismatch,
            "elapsed_seconds": round(time.perf_counter() - started, 3),
        }

    @staticmethod
    def _to_tuple(record: dict) -> tuple:
        return tuple(record.get(col) for col in _COLUMNS)

    # ------------------------------------------------------------------ #
    # 查询
    # ------------------------------------------------------------------ #
    def _count(self) -> int:
        with self._connect() as connection:
            return connection.execute("SELECT COUNT(*) FROM twitter_posts").fetchone()[0]

    def count(self) -> int:
        """返回当前推文记录总数（twitter_posts 表行数）。"""
        with self._connect() as connection:
            exists = connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='twitter_posts'"
            ).fetchone()
            if not exists:
                return 0
            return connection.execute("SELECT COUNT(*) FROM twitter_posts").fetchone()[0]

    def check_integrity(self) -> dict[str, int]:
        """检查推文表完整性：主键重复、关键字段空值、时间字段完整性。

        仅报告检查项与数量，不修正任何数据；is_quote 与 tweet_type 的
        语义差异不在此处视为错误（保留原始数据含义）。
        """
        with self._connect() as connection:
            total = connection.execute("SELECT COUNT(*) FROM twitter_posts").fetchone()[0]
            duplicate_tweet_id = connection.execute(
                "SELECT COUNT(*) FROM (SELECT tweet_id FROM twitter_posts "
                "GROUP BY tweet_id HAVING COUNT(*) > 1)"
            ).fetchone()[0]
            null_tweet_id = connection.execute(
                "SELECT COUNT(*) FROM twitter_posts WHERE tweet_id IS NULL OR tweet_id = ''"
            ).fetchone()[0]
            null_text = connection.execute(
                "SELECT COUNT(*) FROM twitter_posts WHERE text IS NULL OR text = ''"
            ).fetchone()[0]
            null_created_at = connection.execute(
                "SELECT COUNT(*) FROM twitter_posts "
                "WHERE created_at_twitter IS NULL OR created_at_twitter = ''"
            ).fetchone()[0]
        return {
            "total_rows": total,
            "duplicate_tweet_id": duplicate_tweet_id,
            "null_tweet_id": null_tweet_id,
            "null_text": null_text,
            "null_created_at_twitter": null_created_at,
        }

    @staticmethod
    def _build_filters(
        start: str | None,
        end: str | None,
        keyword: str | None,
        tweet_type: str | None,
    ) -> tuple[list[str], list[Any]]:
        """构造推文过滤条件，返回 (conditions, params)，供查询与计数复用。"""
        conditions: list[str] = []
        params: list[Any] = []
        if start:
            conditions.append("created_at_twitter >= ?")
            params.append(start)
        if end:
            # end 为 YYYY-MM-DD，扩展到当日 23:59:59，包含当天全部记录
            conditions.append("created_at_twitter <= ?")
            params.append(f"{end} 23:59:59")
        if keyword:
            conditions.append("text LIKE ?")
            params.append(f"%{keyword}%")
        if tweet_type:
            conditions.append("tweet_type = ?")
            params.append(tweet_type)
        return conditions, params

    def query_posts(
        self,
        start: str | None = None,
        end: str | None = None,
        keyword: str | None = None,
        tweet_type: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict]:
        """按时间 / 关键词 / 类型分页查询推文，按发布时间升序。"""
        conditions, params = self._build_filters(start, end, keyword, tweet_type)
        sql = "SELECT * FROM twitter_posts"
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        sql += " ORDER BY created_at_twitter, tweet_id LIMIT ? OFFSET ?"
        params = params + [limit, offset]
        with self._connect() as connection:
            rows = connection.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def count_posts(
        self,
        start: str | None = None,
        end: str | None = None,
        keyword: str | None = None,
        tweet_type: str | None = None,
    ) -> int:
        """返回符合过滤条件的推文总数（供分页 total 使用）。"""
        conditions, params = self._build_filters(start, end, keyword, tweet_type)
        sql = "SELECT COUNT(*) FROM twitter_posts"
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        with self._connect() as connection:
            return connection.execute(sql, params).fetchone()[0]

    def get_by_tweet_id(self, tweet_id: str) -> dict | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM twitter_posts WHERE tweet_id = ?", (tweet_id,)
            ).fetchone()
        return dict(row) if row else None

    def query_by_time(self, start: str | None, end: str | None) -> list[dict]:
        sql = "SELECT * FROM twitter_posts"
        params: list[Any] = []
        conditions = []
        if start:
            conditions.append("created_at_twitter >= ?")
            params.append(start)
        if end:
            conditions.append("created_at_twitter <= ?")
            params.append(end)
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        sql += " ORDER BY created_at_twitter"
        with self._connect() as connection:
            rows = connection.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def query_by_user(self, twitter_user_id: str) -> list[dict]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM twitter_posts WHERE twitter_user_id = ? "
                "ORDER BY created_at_twitter",
                (twitter_user_id,),
            ).fetchall()
        return [dict(row) for row in rows]
