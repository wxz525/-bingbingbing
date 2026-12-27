import csv
import html
import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import zlib
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.news_tagger import TOPIC_KEYWORDS, tag_row
from app.time_policy import DEFAULT_NEWS_POLICY, NewsTimePolicy, TimeQuality, news_available_at
from app.time_utils import (
    BASIS_DATE,
    BASIS_UNKNOWN,
    BEIJING,
    PRECISION_DATE,
    PRECISION_UNKNOWN,
    ResolvedTime,
    date_only_available,
    precision_rank,
    resolve,
    utc_iso,
    utc_now,
)

logger = logging.getLogger(__name__)

_BEIJING_TZ = timezone(timedelta(hours=8))
_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TAG_PATTERN = re.compile(r"<[^>]+>")
_SPACE_PATTERN = re.compile(r"\s+")
_SUMMARY_NAME_PATTERN = re.compile(r"^(\d{4}-\d{2}-\d{2})-(.+)$")
_MAX_CONTENT_LENGTH = 50_000

# 新闻索引结构版本：改动 news 表字段时递增，旧库会在启动时自动迁移/重建。
NEWS_SCHEMA_VERSION = 2

_NEWS_SCHEMA = """
CREATE TABLE IF NOT EXISTS news (
    news_id TEXT PRIMARY KEY,
    trade_date TEXT NOT NULL,
    title TEXT NOT NULL,
    source TEXT,
    stocks TEXT,
    content BLOB,
    topics TEXT,
    market_level TEXT,
    sentiment TEXT,
    published_at TEXT,
    source_collected_at TEXT,
    available_at TEXT,
    ingested_at TEXT,
    source_timezone TEXT,
    time_precision TEXT,
    availability_basis TEXT,
    raw_published_timestamp TEXT,
    raw_collected_timestamp TEXT,
    raw_date TEXT
);
CREATE INDEX IF NOT EXISTS idx_news_date ON news(trade_date);
CREATE INDEX IF NOT EXISTS idx_news_published_at ON news(published_at);
CREATE INDEX IF NOT EXISTS idx_news_available_at ON news(available_at);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

# 旧库（v1）缺少的时间字段，迁移时逐列补齐（ALTER TABLE ADD COLUMN 可重复执行）
_NEWS_TIME_COLUMNS = (
    ("published_at", "TEXT"),
    ("source_collected_at", "TEXT"),
    ("available_at", "TEXT"),
    ("ingested_at", "TEXT"),
    ("source_timezone", "TEXT"),
    ("time_precision", "TEXT"),
    ("availability_basis", "TEXT"),
    ("raw_published_timestamp", "TEXT"),
    ("raw_collected_timestamp", "TEXT"),
    ("raw_date", "TEXT"),
)

# 财联社新闻 CSV 的列约定（无表头，共 11 列，下标从 0 开始）
_COL_NEWS_ID = 0
_COL_TITLE = 1
_COL_CONTENT = 2
_COL_SOURCE = 3
_COL_STOCKS = 6
_COL_PUBLISHED_TS = 7
_COL_COLLECTED_TS = 8
_COL_RAW_DATE = 9


def _strip_html(raw: str) -> str:
    """把新闻正文 HTML 转成可读纯文本，避免前端再处理标签。"""
    text = html.unescape(_TAG_PATTERN.sub(" ", raw))
    return _SPACE_PATTERN.sub(" ", text).strip()


def _like_pattern(keyword: str) -> str:
    escaped = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _parse_stocks(raw: str) -> list[str]:
    if not raw.strip():
        return []
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(payload, list):
        return []
    codes = []
    for item in payload:
        if isinstance(item, dict):
            code = item.get("stocks_code")
            if isinstance(code, str) and code.strip():
                codes.append(code.strip())
    return codes


def _beijing_date_of(moment) -> str | None:
    return moment.astimezone(BEIJING).date().isoformat() if moment is not None else None


@dataclass
class _NewsTimes:
    """单条新闻的时间解析结果（用于入库与质量统计）。"""

    trade_date: str
    published: ResolvedTime
    collected: ResolvedTime
    raw_date: str
    available_at: str | None
    availability_basis: str
    time_precision: str
    source_timezone: str
    date_mismatch: bool
    collected_before_published: bool


def _extract_row_times(row: list[str], policy: NewsTimePolicy) -> _NewsTimes | None:
    """解析 CSV 行里的三类时间：发布时间戳、采集时间戳、原始日期列。

    - 发布时间（第 8 列）是 Unix 时间戳，代表绝对时刻，统一按 UTC 解释后再折算北京时间。
    - 采集时间（第 9 列）单独保存，不与发布时间互换。
    - 原始日期（第 10 列）保留原样，用于与发布时间折算结果做一致性核对。
    """
    raw_published = row[_COL_PUBLISHED_TS].strip() if len(row) > _COL_PUBLISHED_TS else ""
    raw_collected = row[_COL_COLLECTED_TS].strip() if len(row) > _COL_COLLECTED_TS else ""
    raw_date = row[_COL_RAW_DATE].strip() if len(row) > _COL_RAW_DATE else ""

    published = resolve(raw_published, "UTC") if raw_published else ResolvedTime(raw="", utc=None, precision=PRECISION_UNKNOWN)
    collected = resolve(raw_collected, "UTC") if raw_collected else ResolvedTime(raw="", utc=None, precision=PRECISION_UNKNOWN)

    published_date = _beijing_date_of(published.utc)
    collected_date = _beijing_date_of(collected.utc)
    valid_raw_date = raw_date if _DATE_PATTERN.fullmatch(raw_date) else None

    trade_date = published_date or valid_raw_date or collected_date
    if not trade_date:
        return None

    date_hint = None
    if valid_raw_date:
        try:
            date_hint = date.fromisoformat(valid_raw_date)
        except ValueError:
            date_hint = None

    availability = news_available_at(
        published=published.utc,
        published_precision=published.precision,
        collected=collected.utc,
        date_hint=date_hint,
        policy=policy,
    )

    precision = published.precision
    if availability.available_at is not None and availability.basis == BASIS_DATE:
        # 只有日期时，可用时间虽然被推到了次日零点，但“原始精度”仍是日期级
        precision = PRECISION_DATE if not published.ok else published.precision
    if not published.ok and precision_rank(precision) > precision_rank(PRECISION_DATE):
        precision = PRECISION_DATE

    return _NewsTimes(
        trade_date=trade_date,
        published=published,
        collected=collected,
        raw_date=raw_date,
        available_at=utc_iso(availability.available_at) if availability.available_at else None,
        availability_basis=availability.basis,
        time_precision=precision,
        source_timezone="UTC",
        date_mismatch=bool(published_date and valid_raw_date and published_date != valid_raw_date),
        collected_before_published=bool(
            published.ok and collected.ok and collected.utc < published.utc
        ),
    )


class NewsIndexRepository:
    """把新闻 CSV 建成 SQLite 索引，并提供分页检索。

    首次启动（或源文件更新后）会在后台线程重建索引，
    期间查询接口返回空列表并携带构建状态，不影响其他页面。
    """

    def __init__(
        self,
        csv_path: Path,
        db_path: Path,
        policy: NewsTimePolicy = DEFAULT_NEWS_POLICY,
    ) -> None:
        self._csv_path = Path(csv_path)
        self._db_path = Path(db_path)
        self._policy = policy
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._status = "idle"
        self._indexed_rows = 0
        self._error: str | None = None
        self._quality: dict[str, Any] | None = None
        self._sentiment_overview_cache: tuple[int, list[dict[str, Any]]] | None = None
        # meta 统计需要全表 COUNT / GROUP BY，90 万行要数秒；
        # 索引只会在重建后变化，因此按（状态, 行数）签名缓存，避免每次打开页面都重算。
        self._meta_cache: tuple[tuple[str, int], dict[str, Any]] | None = None

        meta = self._read_meta()
        if (
            meta
            and meta.get("source_mtime") == self._source_mtime_text()
            and meta.get("schema_version") == str(NEWS_SCHEMA_VERSION)
        ):
            self._status = "ready"
            self._indexed_rows = int(meta.get("row_count") or 0)
            self._quality = self._read_quality(meta)
        elif meta:
            # 旧库（缺少时间列）先原地迁移，保证重建期间查询不 500；
            # 迁移只加列/标注来源，不会把旧日期的推定值当作严格可用时间。
            try:
                self.migrate_existing()
                migrated = self._read_meta() or {}
                self._indexed_rows = int(migrated.get("row_count") or 0)
                if not self._csv_path.exists():
                    self._status = "ready"
                    self._quality = self._read_quality(migrated)
            except sqlite3.Error as exc:  # 迁移失败时保留旧库，由后台重建兜底
                logger.warning("新闻索引旧库迁移失败，等待重建：%s", exc)
            if not self._csv_path.exists() and self._status != "ready":
                self._status = "ready"
        elif not self._csv_path.exists():
            self._status = "missing"

    @property
    def csv_path(self) -> Path:
        return self._csv_path

    @property
    def db_path(self) -> Path:
        return self._db_path

    @property
    def policy(self) -> NewsTimePolicy:
        return self._policy

    def _source_mtime_text(self) -> str:
        try:
            return str(self._csv_path.stat().st_mtime_ns)
        except OSError:
            return ""

    def _read_meta(self) -> dict[str, str] | None:
        if not self._db_path.exists():
            return None
        try:
            with sqlite3.connect(f"file:{self._db_path}?mode=ro", uri=True) as connection:
                rows = connection.execute("SELECT key, value FROM meta").fetchall()
        except sqlite3.Error:
            return None
        return {str(key): str(value) for key, value in rows}

    @staticmethod
    def _read_quality(meta: dict[str, str]) -> dict[str, Any] | None:
        raw = meta.get("time_quality")
        if not raw:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return None

    # ------------------------------------------------------------------ #
    # 迁移：给旧库补时间字段，并用“只有日期”的保守口径补齐可用时间
    # ------------------------------------------------------------------ #
    def _backup_before_migration(self) -> str | None:
        """迁移前备份旧库；磁盘空间不足时放弃复制但不阻塞迁移（只做 ADD COLUMN）。"""
        try:
            size = self._db_path.stat().st_size
        except OSError:
            return None
        backup = self._db_path.with_name(f"{self._db_path.name}.bak-v1")
        if backup.exists():
            return str(backup)
        try:
            free = shutil.disk_usage(self._db_path.parent).free
            if free < size * 1.2:
                logger.warning("磁盘剩余空间不足，跳过新闻库备份（迁移只新增列，不会删除旧列）")
                return None
            shutil.copy2(self._db_path, backup)
            return str(backup)
        except OSError as exc:
            logger.warning("新闻库备份失败：%s（继续迁移，只新增列）", exc)
            return None

    def migrate_existing(self) -> dict[str, int]:
        """可重复执行的原地迁移。

        - 只做 ``ADD COLUMN``，不删除、不重写任何已有列。
        - 时间文本统一补齐成毫秒格式，保证与 as_of 的文本比较等价。
        - 旧记录没有可信发布时间：``available_at`` 保持 NULL，``time_precision`` 记为 date，
          ``availability_basis`` 标记 ``legacy_trade_date_unknown``。
          trade_date 只能证明“日期”，不能证明信息当时已公开，因此**不**自动赋予严格可用时间，
          等原始 CSV 重建索引时再按真实发布时间补齐。
        - 逐条流式处理，不把 90 万行一次性读进内存。
        """
        result = {"added_columns": 0, "normalized": 0, "legacy_marked": 0, "backup": 0}
        if not self._db_path.exists():
            return result
        result["backup"] = 1 if self._backup_before_migration() else 0
        with sqlite3.connect(self._db_path) as connection:
            existing = {
                str(row[1]) for row in connection.execute("PRAGMA table_info(news)").fetchall()
            }
            if not existing:
                return result
            for column, column_type in _NEWS_TIME_COLUMNS:
                if column in existing:
                    continue
                connection.execute(f"ALTER TABLE news ADD COLUMN {column} {column_type}")
                result["added_columns"] += 1
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_news_available_at ON news(available_at)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_news_published_at ON news(published_at)"
            )
            # 早期版本写入的是秒级文本（无毫秒位），这里统一成固定毫秒宽度
            for column in ("published_at", "source_collected_at", "available_at", "ingested_at"):
                connection.execute(
                    f"UPDATE news SET {column} = replace({column}, 'Z', '.000Z') "
                    f"WHERE {column} IS NOT NULL AND {column} NOT LIKE '%.%Z'"
                )
                result["normalized"] += connection.total_changes
            # 旧记录：可用时间置空（不把 trade_date 推定成严格可用时间），并记录来源
            connection.execute(
                "UPDATE news SET time_precision = 'date' "
                "WHERE time_precision IS NULL OR time_precision = ''"
            )
            cursor = connection.execute(
                "SELECT news_id FROM news "
                "WHERE availability_basis IS NULL OR availability_basis = ''"
            )
            batch: list[tuple[str, str]] = []
            for (news_id,) in cursor:
                batch.append(("legacy_trade_date_unknown", str(news_id)))
                if len(batch) >= 2000:
                    connection.executemany(
                        "UPDATE news SET availability_basis = ? WHERE news_id = ?", batch
                    )
                    result["legacy_marked"] += len(batch)
                    batch.clear()
            if batch:
                connection.executemany(
                    "UPDATE news SET availability_basis = ? WHERE news_id = ?", batch
                )
                result["legacy_marked"] += len(batch)
            connection.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                ("schema_version", str(NEWS_SCHEMA_VERSION)),
            )
            connection.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                ("migrated_at", utc_iso(utc_now())),
            )
            connection.commit()
        logger.info(
            "新闻索引迁移完成：新增 %s 列，统一 %s 处时间格式，标记 %s 条旧记录来源（可用时间置空）",
            result["added_columns"],
            result["normalized"],
            result["legacy_marked"],
        )
        return result

    def start_background_build(self) -> None:
        with self._lock:
            if self._status == "ready" and not self._is_stale():
                return
            if self._thread is not None and self._thread.is_alive():
                return
            if not self._csv_path.exists():
                self._status = "missing"
                return
            self._status = "building"
            self._error = None
            self._thread = threading.Thread(target=self._build, name="news-index-builder", daemon=True)
            self._thread.start()

    def build(self) -> None:
        """同步构建索引（测试与 CLI 使用；服务启动走 ``start_background_build``）。"""
        self._status = "building"
        self._build()

    def _is_stale(self) -> bool:
        meta = self._read_meta()
        return (
            not meta
            or meta.get("source_mtime") != self._source_mtime_text()
            or meta.get("schema_version") != str(NEWS_SCHEMA_VERSION)
        )

    def _build(self) -> None:
        temp_path = self._db_path.with_name(f"{self._db_path.name}.building-{os.getpid()}")
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        processed = 0
        quality = TimeQuality(source="news")
        try:
            if temp_path.exists():
                temp_path.unlink()
            csv.field_size_limit(10 * 1024 * 1024)
            connection = sqlite3.connect(temp_path)
            try:
                connection.executescript(_NEWS_SCHEMA)
                connection.execute("PRAGMA journal_mode=OFF")
                connection.execute("PRAGMA synchronous=OFF")
                ingested_at = utc_iso(utc_now())
                batch: list[tuple[Any, ...]] = []
                with self._csv_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as handle:
                    for row in csv.reader(handle):
                        if len(row) < 10:
                            continue
                        quality.total += 1
                        news_id = row[_COL_NEWS_ID].strip()
                        title = row[_COL_TITLE].strip()
                        times = _extract_row_times(row, self._policy)
                        if not news_id or times is None:
                            quality.time_unknown += 1
                            quality.sample(news_id or "?", "缺少新闻ID或无法得到任何日期")
                            continue
                        self._account_quality(quality, times, news_id)
                        content_text = _strip_html(row[_COL_CONTENT])[:_MAX_CONTENT_LENGTH]
                        topics, market_level, sentiment = tag_row(
                            title or "", row[_COL_SOURCE].strip(), content_text
                        )
                        batch.append(
                            (
                                news_id,
                                times.trade_date,
                                title or "（无标题）",
                                row[_COL_SOURCE].strip(),
                                json.dumps(_parse_stocks(row[_COL_STOCKS]), ensure_ascii=False),
                                zlib.compress(content_text.encode("utf-8"), 6) if content_text else None,
                                topics,
                                market_level,
                                sentiment,
                                times.published.iso(),
                                times.collected.iso(),
                                times.available_at,
                                ingested_at,
                                times.source_timezone,
                                times.time_precision,
                                times.availability_basis,
                                times.published.raw,
                                times.collected.raw,
                                times.raw_date,
                            )
                        )
                        if len(batch) >= 2000:
                            self._flush_batch(connection, batch)
                            processed += len(batch)
                            batch.clear()
                            with self._lock:
                                self._indexed_rows = processed
                if batch:
                    self._flush_batch(connection, batch)
                    processed += len(batch)
                connection.executemany(
                    "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                    [
                        ("source_mtime", self._source_mtime_text()),
                        ("row_count", str(processed)),
                        ("built_at", datetime.now(_BEIJING_TZ).isoformat(timespec="seconds")),
                        ("schema_version", str(NEWS_SCHEMA_VERSION)),
                        ("time_policy", json.dumps(self._policy.describe(), ensure_ascii=False)),
                        ("time_quality", json.dumps(quality.to_dict(), ensure_ascii=False)),
                    ],
                )
                connection.commit()
            finally:
                connection.close()

            os.replace(temp_path, self._db_path)
            with self._lock:
                self._indexed_rows = processed
                self._status = "ready"
                self._quality = quality.to_dict()
            logger.info(
                "新闻索引构建完成，共 %s 条；时间解析：发布成功 %s，仅日期 %s，未知 %s，异常 %s，"
                "日期不一致 %s，采集早于发布 %s",
                processed,
                quality.parsed_published,
                quality.date_only,
                quality.time_unknown,
                quality.invalid,
                quality.date_mismatch,
                quality.collected_before_published,
            )
            self.warm_caches()
        except Exception as exc:  # noqa: BLE001 - 后台线程需兜底记录，避免静默失败
            logger.exception("新闻索引构建失败", exc_info=exc)
            with self._lock:
                self._status = "error"
                self._error = str(exc)
            if temp_path.exists():
                try:
                    temp_path.unlink()
                except OSError:
                    pass

    @staticmethod
    def _flush_batch(connection: sqlite3.Connection, batch: list[tuple[Any, ...]]) -> None:
        connection.executemany(
            "INSERT OR IGNORE INTO news "
            "(news_id, trade_date, title, source, stocks, content, topics, market_level, sentiment, "
            " published_at, source_collected_at, available_at, ingested_at, source_timezone, "
            " time_precision, availability_basis, raw_published_timestamp, raw_collected_timestamp, raw_date) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            batch,
        )

    @staticmethod
    def _account_quality(quality: TimeQuality, times: "_NewsTimes", news_id: str) -> None:
        """把单条新闻的时间解析情况计入质量统计（流式，不保留正文）。"""
        if times.published.ok:
            quality.parsed_published += 1
            if times.published.precision == PRECISION_DATE:
                quality.date_only += 1
        elif times.published.error:
            quality.invalid += 1
            quality.sample(news_id, f"发布时间解析失败：{times.published.error}")
            quality.date_only += 1
        else:
            quality.date_only += 1
        if times.available_at is None:
            quality.time_unknown += 1
            quality.sample(news_id, "无法确定可用时间")
        elif times.availability_basis == BASIS_DATE:
            quality.estimated_available += 1
        if times.date_mismatch:
            quality.date_mismatch += 1
            quality.sample(
                news_id,
                "发布时间折算日期与原始日期列不一致",
                {"raw_date": times.raw_date, "published": times.published.iso()},
            )
        if times.collected_before_published:
            quality.collected_before_published += 1
            quality.sample(
                news_id,
                "采集时间早于发布时间",
                {"published": times.published.iso(), "collected": times.collected.iso()},
            )

    def status_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "status": self._status,
                "indexed_rows": self._indexed_rows,
                "error": self._error,
                "quality": self._quality,
                "policy": self._policy.describe(),
            }

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(f"file:{self._db_path}?mode=ro", uri=True)

    def is_ready(self) -> bool:
        with self._lock:
            return self._status == "ready"

    def list_news(
        self,
        keyword: str | None,
        start_date: str | None,
        end_date: str | None,
        topics: list[str],
        level: str | None,
        sentiment: str | None,
        page: int,
        page_size: int,
        as_of: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """分页检索新闻。

        ``as_of`` 为历史分析截止时刻（UTC 文本）：给出时只返回
        ``available_at <= as_of`` 的记录，且可用时间未知的记录一律排除（严格模式）。
        """
        if not self._db_path.exists():
            return [], 0
        conditions: list[str] = []
        params: list[Any] = []
        if as_of:
            conditions.append("available_at IS NOT NULL AND available_at <= ?")
            params.append(as_of)
        if keyword:
            pattern = _like_pattern(keyword)
            conditions.append("(title LIKE ? ESCAPE '\\' OR IFNULL(source, '') LIKE ? ESCAPE '\\')")
            params.extend([pattern, pattern])
        if start_date:
            conditions.append("trade_date >= ?")
            params.append(start_date)
        if end_date:
            conditions.append("trade_date <= ?")
            params.append(end_date)
        if topics:
            topic_terms = [f"IFNULL(topics, '') LIKE ?" for _ in topics]
            conditions.append(f"({' OR '.join(topic_terms)})")
            params.extend(f"%{t}%" for t in topics)
        if level:
            levels = [value.strip() for value in level.split(",") if value.strip()]
            if levels:
                conditions.append(
                    f"market_level IN ({', '.join('?' for _ in levels)})"
                )
                params.extend(levels)
        if sentiment:
            sentiments = [value.strip() for value in sentiment.split(",") if value.strip()]
            if sentiments:
                conditions.append(
                    f"sentiment IN ({', '.join('?' for _ in sentiments)})"
                )
                params.extend(sentiments)
        where_sql = f" WHERE {' AND '.join(conditions)}" if conditions else ""

        with self._connect() as connection:
            total = connection.execute(
                f"SELECT COUNT(*) FROM news{where_sql}", params
            ).fetchone()[0]
            rows = connection.execute(
                "SELECT news_id, trade_date, title, source, stocks, topics, market_level, sentiment, "
                "published_at, available_at, time_precision, availability_basis "
                f"FROM news{where_sql} ORDER BY trade_date DESC, rowid DESC LIMIT ? OFFSET ?",
                [*params, page_size, (page - 1) * page_size],
            ).fetchall()

        items = [
            {
                "id": row[0],
                "date": row[1],
                "title": row[2],
                "source": row[3] or None,
                "stocks": json.loads(row[4] or "[]"),
                "topics": [t for t in (row[5] or "").split(",") if t],
                "market_level": row[6] or None,
                "sentiment": row[7] or None,
                "published_at": row[8],
                "available_at": row[9],
                "time_precision": row[10],
                "availability_basis": row[11],
            }
            for row in rows
        ]
        return items, int(total)

    def get_news(self, news_id: str) -> dict[str, Any] | None:
        if not self._db_path.exists():
            return None
        with self._connect() as connection:
            row = connection.execute(
                "SELECT news_id, trade_date, title, source, stocks, content, "
                "topics, market_level, sentiment, published_at, source_collected_at, "
                "available_at, ingested_at, time_precision, availability_basis "
                "FROM news WHERE news_id = ?",
                (news_id,),
            ).fetchone()
        if row is None:
            return None
        content = ""
        if row[5]:
            try:
                content = zlib.decompress(row[5]).decode("utf-8", errors="replace")
            except zlib.error:
                content = bytes(row[5]).decode("utf-8", errors="replace")
        return {
            "id": row[0],
            "date": row[1],
            "title": row[2],
            "source": row[3] or None,
            "stocks": json.loads(row[4] or "[]"),
            "content": content,
            "topics": [t for t in (row[6] or "").split(",") if t],
            "market_level": row[7] or None,
            "sentiment": row[8] or None,
            "published_at": row[9],
            "source_collected_at": row[10],
            "available_at": row[11],
            "ingested_at": row[12],
            "time_precision": row[13],
            "availability_basis": row[14],
        }

    def sample_candidates(
        self,
        keywords: list[str],
        limit: int = 500,
        exclude_keywords: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """按标题关键词取最新候选池，供标注工作台做类型均衡采样（只读）。

        ``exclude_keywords`` 用于在 SQL 层排除高噪声模式（如"融资余额"刷屏）。
        返回字段与 list_news 的行结构一致（id/date/title/source），不含正文。
        """
        if not keywords or not self._db_path.exists():
            return []
        clauses = " OR ".join("title LIKE ? ESCAPE '\\'" for _ in keywords)
        params = [_like_pattern(k) for k in keywords]
        not_clauses: list[str] = []
        for keyword in exclude_keywords or []:
            not_clauses.append("title NOT LIKE ? ESCAPE '\\'")
            params.append(_like_pattern(keyword))
        excluded_sql = f" AND ({' AND '.join(not_clauses)})" if not_clauses else ""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT news_id, trade_date, title, source FROM news "
                f"WHERE ({clauses}){excluded_sql} "
                "ORDER BY trade_date DESC, news_id DESC LIMIT ?",
                params + [limit],
            ).fetchall()
        return [
            {"id": row[0], "date": row[1], "title": row[2], "source": row[3] or None}
            for row in rows
        ]

    def meta(self) -> dict[str, Any]:
        snapshot = self.status_snapshot()
        signature = (str(snapshot["status"]), int(snapshot["indexed_rows"]))
        if self._meta_cache is not None and self._meta_cache[0] == signature:
            return dict(self._meta_cache[1])
        meta = self._compute_meta(snapshot)
        self._meta_cache = (signature, meta)
        return dict(meta)

    def _compute_meta(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        meta = {
            "total": 0,
            "min_date": None,
            "max_date": None,
            "source_count": 0,
            "status": snapshot["status"],
            "indexed_rows": snapshot["indexed_rows"],
            "cache_ready": self._db_path.exists(),
            "min_available_at": None,
            "max_available_at": None,
            "precision_counts": {},
            "time_quality": snapshot.get("quality"),
            "time_policy": snapshot.get("policy"),
        }
        if not self._db_path.exists():
            return meta
        with self._connect() as connection:
            total, min_date, max_date = connection.execute(
                "SELECT COUNT(*), MIN(trade_date), MAX(trade_date) FROM news"
            ).fetchone()
            source_count = connection.execute(
                "SELECT COUNT(DISTINCT source) FROM news WHERE IFNULL(source, '') != ''"
            ).fetchone()[0]
            row = connection.execute(
                "SELECT MIN(available_at), MAX(available_at) FROM news WHERE available_at IS NOT NULL"
            ).fetchone()
            precision_rows = connection.execute(
                "SELECT IFNULL(time_precision, 'unknown') AS p, COUNT(*) FROM news GROUP BY p"
            ).fetchall()
        meta.update(
            total=int(total),
            min_date=min_date,
            max_date=max_date,
            source_count=int(source_count),
            min_available_at=row[0] if row else None,
            max_available_at=row[1] if row else None,
            precision_counts={str(p): int(c) for p, c in precision_rows},
        )
        return meta

    def warm_caches(self) -> None:
        """预热首屏的重查询（全表统计、情绪总览），避免用户首次打开页面等待数秒。"""
        if not self.is_ready() or not self._db_path.exists():
            return
        try:
            self.meta()
            self.sentiment_topic_overview()
        except sqlite3.Error:
            logger.warning("预热新闻统计缓存失败", exc_info=True)

    def sentiment_topic_overview(self, as_of: str | None = None) -> list[dict[str, Any]]:
        """按主题统计新闻情绪分布（全量单次扫描），按行数签名缓存。

        ``as_of`` 给出时先按 ``available_at`` 过滤再聚合：全天均值不会因为晚上发布的
        新闻被提前算进早盘的结论里。
        """
        if not self._db_path.exists():
            return []
        with self._connect() as connection:
            total = int(connection.execute("SELECT COUNT(*) FROM news").fetchone()[0])
            if total == 0:
                return []
            if as_of is None and self._sentiment_overview_cache and self._sentiment_overview_cache[0] == total:
                return self._sentiment_overview_cache[1]

            where_sql = ""
            params: list[Any] = []
            if as_of:
                where_sql = " WHERE available_at IS NOT NULL AND available_at <= ?"
                params.append(as_of)

            columns = ["COUNT(*) AS c_total"]
            for key in TOPIC_KEYWORDS:
                for label in ("", "bullish", "bearish"):
                    # 空 label 表示该主题下的全部新闻
                    if label:
                        columns.append(
                            f"SUM(CASE WHEN sentiment = '{label}' AND IFNULL(topics, '') LIKE '%{key}%' "
                            f"THEN 1 ELSE 0 END) AS c_{key}_{label}"
                        )
                    else:
                        columns.append(
                            f"SUM(CASE WHEN IFNULL(topics, '') LIKE '%{key}%' "
                            f"THEN 1 ELSE 0 END) AS c_{key}_all"
                        )
            sql = f"SELECT {', '.join(columns)} FROM news{where_sql}"
            cursor = connection.execute(sql, params)
            names = [description[0] for description in cursor.description]
            row = cursor.fetchone()
            values = dict(zip(names, (int(v or 0) for v in row)))

        overview = []
        for key in TOPIC_KEYWORDS:
            topic_total = int(values.get(f"c_{key}_all", 0))
            bullish = int(values.get(f"c_{key}_bullish", 0))
            bearish = int(values.get(f"c_{key}_bearish", 0))
            overview.append(
                {
                    "topic": key,
                    "total": topic_total,
                    "bullish": bullish,
                    "bearish": bearish,
                    "neutral": max(0, topic_total - bullish - bearish),
                }
            )
        if as_of is None:
            self._sentiment_overview_cache = (total, overview)
        return overview

    def sentiment_series(
        self,
        topic: str,
        start_date: str | None,
        end_date: str | None,
        bucket: str,
        as_of: str | None = None,
    ) -> list[dict[str, Any]]:
        """按日期/周聚合指定主题的情绪计数。

        ``as_of`` 给出时先按 ``available_at`` 过滤，再按日/周分组：
        不能先算出全天均值再按日期截断，否则盘后新闻会被提前使用。
        """
        if not self._db_path.exists():
            return []
        conditions = ["IFNULL(topics, '') LIKE ?"]
        params: list[Any] = [f"%{topic}%"]
        if as_of:
            conditions.append("available_at IS NOT NULL AND available_at <= ?")
            params.append(as_of)
        if start_date:
            conditions.append("trade_date >= ?")
            params.append(start_date)
        if end_date:
            conditions.append("trade_date <= ?")
            params.append(end_date)
        where_sql = f" WHERE {' AND '.join(conditions)}"

        if bucket == "week":
            group_expr = "strftime('%Y-%W', trade_date)"
            select_date = "MIN(trade_date)"
        else:
            group_expr = "trade_date"
            select_date = "trade_date"

        sql = (
            f"SELECT {select_date} AS bucket_date, "
            "SUM(CASE WHEN sentiment = 'bullish' THEN 1 ELSE 0 END) AS bullish, "
            "SUM(CASE WHEN sentiment = 'bearish' THEN 1 ELSE 0 END) AS bearish, "
            "COUNT(*) AS total "
            f"FROM news{where_sql} GROUP BY {group_expr} ORDER BY bucket_date"
        )
        with self._connect() as connection:
            rows = connection.execute(sql, params).fetchall()

        points = []
        for row in rows:
            bucket_date, bullish, bearish, total = row
            bullish, bearish, total = int(bullish or 0), int(bearish or 0), int(total or 0)
            points.append(
                {
                    "date": bucket_date,
                    "bullish": bullish,
                    "bearish": bearish,
                    "neutral": max(0, total - bullish - bearish),
                    "total": total,
                }
            )
        return points


def _report_available(report_date: Any) -> tuple[str | None, str]:
    """研报只有文件名/正文里的日期：按“次日零点（北京）”推定可用时间。"""
    text = str(report_date or "").strip()
    if not text:
        return None, BASIS_UNKNOWN
    try:
        day = date.fromisoformat(text[:10])
    except ValueError:
        return None, BASIS_UNKNOWN
    return utc_iso(date_only_available(day, BEIJING)), BASIS_DATE


class SummaryRepository:
    """从 SQLite 数据库读取研报列表与详情（只读）。"""

    _REPORTS_SCHEMA = """
    CREATE TABLE IF NOT EXISTS research_reports (
        report_id     INTEGER PRIMARY KEY AUTOINCREMENT,
        name          TEXT NOT NULL,
        relative_path TEXT NOT NULL UNIQUE,
        title         TEXT,
        report_date   TEXT,
        institution   TEXT,
        content       TEXT NOT NULL,
        content_hash  TEXT NOT NULL,
        file_size     INTEGER,
        encoding      TEXT,
        topics        TEXT,
        market_level  TEXT,
        sentiment     TEXT,
        imported_at   TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_reports_date ON research_reports(report_date);
    CREATE INDEX IF NOT EXISTS idx_reports_name ON research_reports(name);
    CREATE TABLE IF NOT EXISTS import_log (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        source_file    TEXT NOT NULL,
        file_hash      TEXT NOT NULL,
        raw_count      INTEGER NOT NULL DEFAULT 0,
        valid_count    INTEGER NOT NULL DEFAULT 0,
        imported_count INTEGER NOT NULL DEFAULT 0,
        skipped_count  INTEGER NOT NULL DEFAULT 0,
        started_at     TEXT,
        finished_at    TEXT,
        status         TEXT NOT NULL DEFAULT 'success'
    );
    """

    def __init__(self, db_path: Path) -> None:
        self._db_path = Path(db_path)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def init_schema(self) -> None:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(self._REPORTS_SCHEMA)

    @staticmethod
    def _parse_topics(value: Any) -> list[str]:
        if not value:
            return []
        try:
            parsed = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return []
        return list(parsed) if isinstance(parsed, list) else []

    def _load(self) -> list[dict[str, Any]]:
        if not self._db_path.exists():
            return []
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT name, report_date AS date, institution, title, topics, market_level, sentiment
                FROM research_reports
                ORDER BY report_date DESC, name DESC
                """
            ).fetchall()
        items: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["topics"] = self._parse_topics(item.get("topics"))
            available_at, basis = _report_available(item.get("date"))
            item["published_at"] = None
            item["available_at"] = available_at
            item["availability_basis"] = basis
            item["time_precision"] = PRECISION_DATE if basis == BASIS_DATE else PRECISION_UNKNOWN
            items.append(item)
        return items

    def list_summaries(
        self,
        keyword: str | None,
        topics: list[str],
        level: str | None,
        sentiment: str | None,
        start_date: str | None,
        end_date: str | None,
        page: int,
        page_size: int,
        as_of: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        items = self._load()
        if as_of:
            # 严格口径：只有可用时间已到才允许进入历史分析，日期未知的一律排除
            items = [
                item
                for item in items
                if item.get("available_at") and str(item["available_at"]) <= as_of
            ]
        if keyword:
            text = keyword.lower()
            items = [
                item
                for item in items
                if text in (item.get("title") or "").lower()
                or text in (item.get("institution") or "").lower()
            ]
        if topics:
            items = [
                item
                for item in items
                if any(t in item.get("topics", []) for t in topics)
            ]
        if level:
            levels = [value.strip() for value in level.split(",") if value.strip()]
            if levels:
                items = [item for item in items if item.get("market_level") in levels]
        if sentiment:
            sentiments = [value.strip() for value in sentiment.split(",") if value.strip()]
            if sentiments:
                items = [item for item in items if item.get("sentiment") in sentiments]
        if start_date:
            items = [item for item in items if (item.get("date") or "") >= start_date]
        if end_date:
            items = [item for item in items if (item.get("date") or "") <= end_date]
        items = sorted(items, key=lambda item: item.get("date") or "", reverse=True)
        total = len(items)
        start = (page - 1) * page_size
        return items[start : start + page_size], total

    def items_matching(
        self,
        topic: str | None,
        start_date: str | None,
        end_date: str | None,
        as_of: str | None = None,
    ) -> list[dict[str, Any]]:
        """按主题与日期范围过滤摘要条目（供情绪指数等聚合使用）。

        ``as_of`` 给出时先按可用时间过滤，避免用到截止时间之后才发布的研报。
        """
        result = []
        for item in self._load():
            if as_of and not (item.get("available_at") and str(item["available_at"]) <= as_of):
                continue
            if topic and topic not in item.get("topics", []):
                continue
            date = item.get("date") or ""
            if start_date and date < start_date:
                continue
            if end_date and date > end_date:
                continue
            result.append(item)
        return result

    def get_summary(self, name: str) -> dict[str, Any] | None:
        if not self._db_path.exists():
            return None
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT name, report_date AS date, institution, title, topics, market_level, sentiment, content
                FROM research_reports
                WHERE name = ?
                ORDER BY report_id
                LIMIT 1
                """,
                (name,),
            ).fetchone()
        if row is None:
            return None
        item = dict(row)
        item["topics"] = self._parse_topics(item.get("topics"))
        return item
