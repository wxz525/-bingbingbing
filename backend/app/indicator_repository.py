"""宏观指标数据接入 Repository。

基于 SQLite 存储指标元数据（dim_indicator）与观测值（indicator）。
从原始 Excel 经 data_cleaning.wide_to_long 宽转长后写入，全程参数化 SQL、
事务保护、外键约束与唯一约束，重复导入不会导致数据翻倍。
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any

from app.data_cleaning import read_excel_sheets, wide_to_long

_BATCH_SIZE = 5000

_DIM_SCHEMA = """
CREATE TABLE IF NOT EXISTS dim_indicator (
    indicator_id    INTEGER PRIMARY KEY,
    sheet_code      TEXT NOT NULL,
    seq_name        TEXT NOT NULL,
    display_name    TEXT NOT NULL,
    indicator_name  TEXT,
    unit            TEXT,
    country         TEXT,
    frequency       TEXT,
    source_name     TEXT,
    semantic_status TEXT NOT NULL DEFAULT 'unknown',
    start_date      TEXT,
    end_date        TEXT,
    row_count       INTEGER,
    UNIQUE(sheet_code, seq_name)
);
"""

_INDICATOR_SCHEMA = """
CREATE TABLE IF NOT EXISTS indicator (
    indicator_id INTEGER NOT NULL,
    trade_date   TEXT NOT NULL,
    value        REAL NOT NULL,
    PRIMARY KEY(indicator_id, trade_date),
    FOREIGN KEY(indicator_id) REFERENCES dim_indicator(indicator_id)
);
CREATE INDEX IF NOT EXISTS idx_indicator_trade_date ON indicator(trade_date);
"""

_METADATA_UPSERT = """
INSERT INTO dim_indicator
    (sheet_code, seq_name, display_name, indicator_name, unit, country,
     frequency, source_name, semantic_status, start_date, end_date, row_count)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(sheet_code, seq_name) DO UPDATE SET
    display_name = excluded.display_name,
    start_date   = excluded.start_date,
    end_date     = excluded.end_date,
    row_count    = excluded.row_count
"""

_INSERT_IGNORE = """
INSERT OR IGNORE INTO indicator (indicator_id, trade_date, value)
VALUES (?, ?, ?)
"""


class IndicatorRepository:
    """指标元数据与观测值的 SQLite 读写。"""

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
            connection.executescript(_DIM_SCHEMA + _INDICATOR_SCHEMA)

    # ------------------------------------------------------------------ #
    # 导入
    # ------------------------------------------------------------------ #
    def import_from_excel(self, excel_path: str | Path) -> dict[str, Any]:
        """从原始 Excel 读取、宽转长并写入（含逐 Sheet 统计）。"""
        sheets = read_excel_sheets(excel_path)

        all_records: list[dict] = []
        sheet_stats: list[dict] = []
        for sheet_code, rows in sheets.items():
            result = wide_to_long(rows, sheet_code)
            all_records.extend(result["records"])
            sheet_stats.append(result["stats"])

        metadata_rows, per_indicator = self._build_metadata(all_records)
        observations = [
            (record["sheet_code"], record["seq_name"], record["trade_date"], record["value"])
            for record in all_records
        ]

        started = time.perf_counter()
        write_stats = self.import_data(metadata_rows, observations)
        elapsed = time.perf_counter() - started

        return {
            "excel_path": str(excel_path),
            "sheet_count": len(sheet_stats),
            "indicator_count": len(metadata_rows),
            "observation_records": len(all_records),
            "null_skipped": sum(s["null_count"] for s in sheet_stats),
            "invalid_date": sum(s["invalid_date_count"] for s in sheet_stats),
            "non_numeric": sum(s["non_numeric_count"] for s in sheet_stats),
            "duplicate_in_conversion": sum(s["duplicate_count"] for s in sheet_stats),
            "inserted": write_stats["inserted"],
            "skipped_existing": write_stats["skipped"],
            "elapsed_seconds": round(elapsed, 3),
            "sheets": sheet_stats,
        }

    def import_data(
        self,
        metadata_rows: list[tuple],
        observations: list[tuple[str, str, str, float]],
    ) -> dict[str, int]:
        """事务化写入元数据与观测值（observations 为 (sheet_code, seq_name, trade_date, value)）。"""
        with self._connect() as connection:
            connection.executemany(_METADATA_UPSERT, metadata_rows)

            id_map = {
                (row["sheet_code"], row["seq_name"]): row["indicator_id"]
                for row in connection.execute(
                    "SELECT indicator_id, sheet_code, seq_name FROM dim_indicator"
                )
            }

            before = connection.execute("SELECT COUNT(*) FROM indicator").fetchone()[0]

            batch: list[tuple[int, str, float]] = []
            for sheet_code, seq_name, trade_date, value in observations:
                key = (sheet_code, seq_name)
                if key not in id_map:
                    raise ValueError(f"观测引用了未定义的指标: {sheet_code}-{seq_name}")
                batch.append((id_map[key], trade_date, value))
                if len(batch) >= _BATCH_SIZE:
                    connection.executemany(_INSERT_IGNORE, batch)
                    batch.clear()
            if batch:
                connection.executemany(_INSERT_IGNORE, batch)

            after = connection.execute("SELECT COUNT(*) FROM indicator").fetchone()[0]

        inserted = after - before
        return {
            "metadata_count": len(metadata_rows),
            "inserted": inserted,
            "skipped": len(observations) - inserted,
        }

    @staticmethod
    def _build_metadata(records: list[dict]) -> tuple[list[tuple], dict]:
        """按 (sheet_code, seq_name) 聚合起止日期与行数，生成 81 条元数据。"""
        agg: dict[tuple[str, str], dict] = {}
        for record in records:
            key = (record["sheet_code"], record["seq_name"])
            trade_date = record["trade_date"]
            item = agg.get(key)
            if item is None:
                agg[key] = {"min": trade_date, "max": trade_date, "count": 1}
            else:
                if trade_date < item["min"]:
                    item["min"] = trade_date
                if trade_date > item["max"]:
                    item["max"] = trade_date
                item["count"] += 1

        rows = []
        for (sheet_code, seq_name), item in agg.items():
            rows.append(
                (
                    sheet_code,
                    seq_name,
                    f"{sheet_code}-{seq_name}",
                    None,  # indicator_name 无可靠来源，保持 NULL
                    None,  # unit
                    None,  # country
                    None,  # frequency
                    None,  # source_name
                    "unknown",
                    item["min"],
                    item["max"],
                    item["count"],
                )
            )
        rows.sort(key=lambda r: (r[0], r[1]))
        return rows, agg

    # ------------------------------------------------------------------ #
    # 查询
    # ------------------------------------------------------------------ #
    def count(self) -> int:
        """返回当前指标观测记录总数（indicator 表行数）。"""
        with self._connect() as connection:
            exists = connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='indicator'"
            ).fetchone()
            if not exists:
                return 0
            return connection.execute("SELECT COUNT(*) FROM indicator").fetchone()[0]

    def list_indicators(self) -> list[dict]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM dim_indicator ORDER BY sheet_code, seq_name"
            ).fetchall()
        return [dict(row) for row in rows]

    def get_series(
        self,
        indicator_id: int,
        start: str | None = None,
        end: str | None = None,
    ) -> list[dict]:
        sql = "SELECT trade_date, value FROM indicator WHERE indicator_id = ?"
        params: list[Any] = [indicator_id]
        if start:
            sql += " AND trade_date >= ?"
            params.append(start)
        if end:
            sql += " AND trade_date <= ?"
            params.append(end)
        sql += " ORDER BY trade_date"
        with self._connect() as connection:
            rows = connection.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def indicator_stats(self) -> list[dict]:
        sql = """
        SELECT d.indicator_id, d.sheet_code, d.seq_name, d.display_name,
               COUNT(i.trade_date) AS row_count,
               MIN(i.trade_date) AS start_date,
               MAX(i.trade_date) AS end_date
        FROM dim_indicator d
        LEFT JOIN indicator i ON d.indicator_id = i.indicator_id
        GROUP BY d.indicator_id
        ORDER BY d.sheet_code, d.seq_name
        """
        with self._connect() as connection:
            rows = connection.execute(sql).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------ #
    # 完整性检查
    # ------------------------------------------------------------------ #
    def check_integrity(self) -> dict[str, int]:
        with self._connect() as connection:
            dim_count = connection.execute("SELECT COUNT(*) FROM dim_indicator").fetchone()[0]
            obs_count = connection.execute("SELECT COUNT(*) FROM indicator").fetchone()[0]
            orphan = connection.execute(
                "SELECT COUNT(*) FROM indicator i "
                "WHERE NOT EXISTS (SELECT 1 FROM dim_indicator d WHERE d.indicator_id = i.indicator_id)"
            ).fetchone()[0]
            duplicates = connection.execute(
                "SELECT COUNT(*) FROM ("
                "SELECT indicator_id, trade_date FROM indicator "
                "GROUP BY indicator_id, trade_date HAVING COUNT(*) > 1)"
            ).fetchone()[0]
            null_date = connection.execute(
                "SELECT COUNT(*) FROM indicator WHERE trade_date IS NULL"
            ).fetchone()[0]
            null_value = connection.execute(
                "SELECT COUNT(*) FROM indicator WHERE value IS NULL"
            ).fetchone()[0]
        return {
            "dim_indicator_rows": dim_count,
            "indicator_rows": obs_count,
            "orphan_indicator_ids": orphan,
            "duplicate_keys": duplicates,
            "null_trade_date": null_date,
            "null_value": null_value,
        }
