"""经济日历数据接入 Repository。

基于 SQLite 存储经济日历事件（event_calendar）。从原始 Excel 清洗后写入，
严格区分单值 / 区间 / 注释 / 未公布 / 空值 / 畸形值，保留原始文本，
采用稳定 event_id 与唯一约束实现幂等导入。
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
import time
from collections import Counter
from pathlib import Path
from typing import Any

from app.data_cleaning import clean_text, parse_date, read_excel_sheets, safe_float

_SCHEMA = """
CREATE TABLE IF NOT EXISTS event_calendar (
    event_id          TEXT PRIMARY KEY,
    occur_date        TEXT NOT NULL,
    occur_time        TEXT NOT NULL,
    occur_datetime    TEXT NOT NULL,
    indicator_name    TEXT NOT NULL,
    home_country      INTEGER NOT NULL,
    indicator_former  REAL,
    indicator_forecast REAL,
    indicator_fact    REAL,
    former_raw        TEXT,
    forecast_raw      TEXT,
    fact_raw          TEXT,
    UNIQUE(occur_date, home_country, indicator_name)
);
CREATE INDEX IF NOT EXISTS idx_event_calendar_date ON event_calendar(occur_date);
CREATE INDEX IF NOT EXISTS idx_event_calendar_indicator ON event_calendar(indicator_name);
CREATE INDEX IF NOT EXISTS idx_event_calendar_country ON event_calendar(home_country);
"""

_UPSERT = """
INSERT INTO event_calendar
    (event_id, occur_date, occur_time, occur_datetime, indicator_name, home_country,
     indicator_former, indicator_forecast, indicator_fact,
     former_raw, forecast_raw, fact_raw)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(occur_date, home_country, indicator_name) DO UPDATE SET
    occur_time        = excluded.occur_time,
    occur_datetime    = excluded.occur_datetime,
    indicator_former  = excluded.indicator_former,
    indicator_forecast = excluded.indicator_forecast,
    indicator_fact    = excluded.indicator_fact,
    former_raw        = excluded.former_raw,
    forecast_raw      = excluded.forecast_raw,
    fact_raw          = excluded.fact_raw
"""

_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")
_RANGE_RE = re.compile(r"^-?\d+(?:\.\d+)?\s*-\s*-?\d+(?:\.\d+)?$")
_NOTE_OPEN = re.compile(r"[\(（]")


class CalendarRepository:
    """经济日历事件的 SQLite 读写。"""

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
    # 清洗规则（静态方法，便于单测）
    # ------------------------------------------------------------------ #
    @staticmethod
    def _normalize_time(value: Any) -> str | None:
        """统一时间为 HH:MM；无效返回 None。"""
        if value is None:
            return None
        text = str(value).strip()
        match = _TIME_RE.match(text)
        if not match:
            return None
        hour, minute = int(match.group(1)), int(match.group(2))
        if hour > 23 or minute > 59:
            return None
        return f"{hour:02d}:{minute:02d}"

    @staticmethod
    def _parse_value(raw: Any) -> tuple[float | None, str | None, str]:
        """解析单个指标值，返回 (数值, 原始文本, 分类)。

        分类：numeric / range / note / not_published / empty / malformed
        """
        if raw is None:
            return None, None, "empty"
        text = str(raw).strip()
        if text == "":
            return None, None, "empty"

        number = safe_float(raw)
        if number is not None:
            return number, text, "numeric"
        if "未公布" in text:
            return None, text, "not_published"
        if _NOTE_OPEN.search(text):
            lead = _NOTE_OPEN.split(text, maxsplit=1)[0].strip()
            return safe_float(lead), text, "note"
        if _RANGE_RE.match(text):
            return None, text, "range"
        return None, text, "malformed"

    @staticmethod
    def _build_event_id(occur_date: str, home_country: int, indicator_name: str) -> str:
        key = f"{occur_date}|{home_country}|{indicator_name}"
        return hashlib.sha1(key.encode("utf-8")).hexdigest()

    # ------------------------------------------------------------------ #
    # 导入
    # ------------------------------------------------------------------ #
    def import_from_excel(self, excel_path: str | Path) -> dict[str, Any]:
        sheets = read_excel_sheets(excel_path)
        sheet_name = next(iter(sheets))
        result = self.import_rows(sheets[sheet_name])
        result["excel_path"] = str(excel_path)
        result["sheet_name"] = sheet_name
        return result

    def import_rows(self, rows: list[dict]) -> dict[str, Any]:
        started = time.perf_counter()
        records: list[tuple] = []
        invalid_date = 0
        invalid_time = 0
        value_stats = {
            field: Counter()
            for field in ("former", "forecast", "fact")
        }

        for row in rows:
            former_val, former_raw, former_cat = self._parse_value(row.get("IndicatorFormer"))
            forecast_val, forecast_raw, forecast_cat = self._parse_value(row.get("IndicatorForecast"))
            fact_val, fact_raw, fact_cat = self._parse_value(row.get("IndicatorFact"))
            value_stats["former"][former_cat] += 1
            value_stats["forecast"][forecast_cat] += 1
            value_stats["fact"][fact_cat] += 1

            parsed_date = parse_date(row.get("OccurDate"))
            if parsed_date is None:
                invalid_date += 1
                continue
            occur_date = parsed_date.isoformat()

            occur_time = self._normalize_time(row.get("OccurTime"))
            if occur_time is None:
                invalid_time += 1
                continue

            country_raw = row.get("HomeCountry")
            indicator_name = clean_text(row.get("IndicatorName"))
            if country_raw is None or country_raw == "" or indicator_name == "":
                # 原始数据中不存在；防御性跳过，计入 skipped
                continue
            home_country = int(country_raw)
            occur_datetime = f"{occur_date} {occur_time}"
            event_id = self._build_event_id(occur_date, home_country, indicator_name)

            records.append(
                (
                    event_id,
                    occur_date,
                    occur_time,
                    occur_datetime,
                    indicator_name,
                    home_country,
                    former_val,
                    forecast_val,
                    fact_val,
                    former_raw,
                    forecast_raw,
                    fact_raw,
                )
            )

        processed = len(records)
        before = self._count()
        with self._connect() as connection:
            connection.executemany(_UPSERT, records)
        after = self._count()

        inserted = after - before
        updated = processed - inserted
        skipped = len(rows) - processed

        return {
            "excel_rows": len(rows),
            "processed": processed,
            "inserted": inserted,
            "updated": updated,
            "skipped": skipped,
            "invalid_date": invalid_date,
            "invalid_time": invalid_time,
            "value_stats": {field: dict(counter) for field, counter in value_stats.items()},
            "elapsed_seconds": round(time.perf_counter() - started, 3),
        }

    # ------------------------------------------------------------------ #
    # 查询 / 完整性
    # ------------------------------------------------------------------ #
    def _count(self) -> int:
        with self._connect() as connection:
            return connection.execute("SELECT COUNT(*) FROM event_calendar").fetchone()[0]

    @staticmethod
    def _build_filters(
        start: str | None,
        end: str | None,
        home_country: int | None,
        indicator: str | None,
    ) -> tuple[list[str], list[Any]]:
        """构造事件过滤条件，返回 (conditions, params)，供查询与计数复用。"""
        conditions: list[str] = []
        params: list[Any] = []
        if start:
            conditions.append("occur_date >= ?")
            params.append(start)
        if end:
            conditions.append("occur_date <= ?")
            params.append(end)
        if home_country is not None:
            conditions.append("home_country = ?")
            params.append(home_country)
        if indicator:
            conditions.append("indicator_name = ?")
            params.append(indicator)
        return conditions, params

    def query_events(
        self,
        start: str | None = None,
        end: str | None = None,
        home_country: int | None = None,
        indicator: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict]:
        """按日期范围 / 国家 / 指标名称查询经济日历事件。

        返回按 occur_date、occur_time 升序排列的事件列表，每个元素保留全部
        业务字段（含 former_raw、forecast_raw、fact_raw 原始值文本）。
        home_country 为原始数字国家代码，不做名称映射。
        """
        conditions, params = self._build_filters(start, end, home_country, indicator)
        sql = "SELECT * FROM event_calendar"
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        sql += " ORDER BY occur_date, occur_time LIMIT ? OFFSET ?"
        params = params + [limit, offset]
        with self._connect() as connection:
            rows = connection.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def get_event(self, event_id: str) -> dict | None:
        """按稳定 event_id 精确查询单个日历事件；不存在返回 None。"""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM event_calendar WHERE event_id = ?", (event_id,)
            ).fetchone()
        return dict(row) if row else None

    def count_events(
        self,
        start: str | None = None,
        end: str | None = None,
        home_country: int | None = None,
        indicator: str | None = None,
    ) -> int:
        """返回符合过滤条件的事件总数（供分页 total 使用）。"""
        conditions, params = self._build_filters(start, end, home_country, indicator)
        sql = "SELECT COUNT(*) FROM event_calendar"
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        with self._connect() as connection:
            return connection.execute(sql, params).fetchone()[0]

    def check_integrity(self) -> dict[str, int]:
        with self._connect() as connection:
            total = connection.execute("SELECT COUNT(*) FROM event_calendar").fetchone()[0]
            dup_event_id = connection.execute(
                "SELECT COUNT(*) FROM (SELECT event_id FROM event_calendar "
                "GROUP BY event_id HAVING COUNT(*) > 1)"
            ).fetchone()[0]
            dup_natural = connection.execute(
                "SELECT COUNT(*) FROM (SELECT occur_date, home_country, indicator_name "
                "FROM event_calendar GROUP BY occur_date, home_country, indicator_name "
                "HAVING COUNT(*) > 1)"
            ).fetchone()[0]
            null_date = connection.execute(
                "SELECT COUNT(*) FROM event_calendar WHERE occur_date IS NULL OR occur_date = ''"
            ).fetchone()[0]
            null_time = connection.execute(
                "SELECT COUNT(*) FROM event_calendar WHERE occur_time IS NULL OR occur_time = ''"
            ).fetchone()[0]
            null_indicator = connection.execute(
                "SELECT COUNT(*) FROM event_calendar WHERE indicator_name IS NULL OR indicator_name = ''"
            ).fetchone()[0]
            null_country = connection.execute(
                "SELECT COUNT(*) FROM event_calendar WHERE home_country IS NULL"
            ).fetchone()[0]
        return {
            "total_rows": total,
            "duplicate_event_id": dup_event_id,
            "duplicate_natural_key": dup_natural,
            "null_occur_date": null_date,
            "null_occur_time": null_time,
            "null_indicator_name": null_indicator,
            "null_home_country": null_country,
        }
