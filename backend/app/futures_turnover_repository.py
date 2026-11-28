"""商品期货日成交额数据接入 Repository。

基于 SQLite 单表存储商品期货日成交额（commodity_futures_turnover），以交易日
trade_date 作为稳定主键实现幂等导入：重复导入走 ON CONFLICT DO UPDATE，且不
更新 imported_at（保留首次入库时间），updated_at 仅在冲突更新时刷新。

设计约束（来自数据质量分析报告）：
- trade_date 是唯一主键，不使用自增 ID。
- 单位固定为「万亿元」，必须独立保存为 unit 字段，不依赖列名或前端。
- turnover 使用 REAL，不做单位换算，始终保存源文件中的万亿元数值。
- 不剔除统计异常值（偏大、日环比跳变），不推断节假日/交易日历。
- 零值允许入库；负值、空值、非法数值（NaN/Inf/不可解析文本）跳过并计入 skipped，
  同时记录异常原因与有限样例。
- 数据库级错误回滚整个事务并向上抛出；不使用 INSERT OR REPLACE。
"""
from __future__ import annotations

import math
import sqlite3
import time
from collections import Counter
from pathlib import Path
from typing import Any, Iterator

from app.data_cleaning import clean_text, parse_date, safe_float

_BATCH_SIZE = 500

_EXPECTED_SHEET = "Sheet1"
_EXPECTED_HEADER = ("日期", "成交额（万亿元）")

_UNIT = "万亿元"

_MAX_SKIPPED_SAMPLES = 20

_SCHEMA = """
CREATE TABLE IF NOT EXISTS commodity_futures_turnover (
    trade_date   TEXT PRIMARY KEY,
    turnover     REAL NOT NULL,
    unit         TEXT NOT NULL DEFAULT '万亿元',
    source_file  TEXT,
    imported_at  TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at   TEXT
);
"""

# 注意：UPDATE 集合不包含 imported_at，冲突更新时保留首次入库时间；
# updated_at 仅在冲突更新时刷新（首次插入不在字段列表中，保持 NULL）。
_UPSERT = """
INSERT INTO commodity_futures_turnover (trade_date, turnover, unit, source_file)
VALUES (?, ?, ?, ?)
ON CONFLICT(trade_date) DO UPDATE SET
    turnover     = excluded.turnover,
    unit         = excluded.unit,
    source_file  = excluded.source_file,
    updated_at   = datetime('now')
"""


class FuturesTurnoverRepository:
    """商品期货日成交额的 SQLite 读写。"""

    def __init__(self, db_path: str | Path) -> None:
        self._db_path = str(db_path)

    # ------------------------------------------------------------------ #
    # 连接 / 建表
    # ------------------------------------------------------------------ #
    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._db_path)
        connection.row_factory = sqlite3.Row
        return connection

    def init_schema(self) -> None:
        with self._connect() as connection:
            connection.executescript(_SCHEMA)

    # ------------------------------------------------------------------ #
    # 字段清洗（静态，便于单测）
    # ------------------------------------------------------------------ #
    @staticmethod
    def _clean_row(row: dict) -> tuple[dict | None, dict]:
        """清洗单行，返回 (记录 dict 或 None, 统计 dict)。

        任一必填字段异常则整条跳过，reasons 收集全部异常原因，
        供字段级统计使用。零值允许入库；负值/NaN/Inf/空值/非法文本拒绝。
        """
        reasons: list[str] = []

        date_raw = row.get("日期")
        parsed = parse_date(date_raw)
        trade_date = parsed.isoformat() if parsed is not None else None
        if trade_date is None:
            reasons.append("invalid_date")

        turnover_raw = row.get("成交额（万亿元）")
        turnover = safe_float(turnover_raw)
        if turnover is None:
            # safe_float 返回 None：可能是空值、不可解析文本，或 NaN/Inf
            if turnover_raw is None or (isinstance(turnover_raw, str) and not turnover_raw.strip()):
                reasons.append("turnover_empty")
            elif isinstance(turnover_raw, (int, float)) and not isinstance(turnover_raw, bool):
                try:
                    if not math.isfinite(float(turnover_raw)):
                        reasons.append("turnover_not_finite")
                    else:
                        reasons.append("turnover_non_numeric")
                except (TypeError, ValueError):
                    reasons.append("turnover_non_numeric")
            else:
                reasons.append("turnover_non_numeric")
            turnover_val: float | None = None
        elif turnover < 0:
            reasons.append("turnover_negative")
            turnover_val = None
        else:
            turnover_val = turnover

        stats: dict[str, Any] = {
            "reasons": reasons,
            "date_raw": date_raw,
            "turnover_raw": turnover_raw,
        }
        if reasons:
            return None, stats

        return {"trade_date": trade_date, "turnover": turnover_val}, stats

    # ------------------------------------------------------------------ #
    # 导入
    # ------------------------------------------------------------------ #
    def import_from_excel(self, excel_path: str | Path) -> dict[str, Any]:
        """用 openpyxl 只读模式逐行流式读取，校验工作表与表头后写入。"""
        try:
            import openpyxl
        except ImportError as exc:  # pragma: no cover - 依赖缺失时给出明确提示
            raise ImportError("读取 Excel 需要 openpyxl，请先执行：pip install openpyxl") from exc

        workbook = openpyxl.load_workbook(excel_path, read_only=True, data_only=True)
        source_file = Path(excel_path).name
        try:
            if _EXPECTED_SHEET not in workbook.sheetnames:
                raise ValueError(
                    f"未找到预期工作表 '{_EXPECTED_SHEET}'，实际工作表: {workbook.sheetnames}"
                )
            worksheet = workbook[_EXPECTED_SHEET]
            row_iter = worksheet.iter_rows(values_only=True)
            header = next(row_iter, None)
            if header is None:
                raise ValueError(f"工作表 '{_EXPECTED_SHEET}' 为空，无表头")
            header_keys = tuple(
                clean_text(cell) if cell is not None else "" for cell in header
            )
            if header_keys != _EXPECTED_HEADER:
                raise ValueError(
                    f"表头不匹配，预期 {_EXPECTED_HEADER}，实际 {header_keys}"
                )

            def gen() -> Iterator[dict]:
                for row in row_iter:
                    if row is None:
                        continue
                    # 跳过整行空值（防御性）
                    if all(
                        cell is None or (isinstance(cell, str) and cell.strip() == "")
                        for cell in row
                    ):
                        continue
                    yield dict(zip(header_keys, row))

            result = self._import(gen(), source_file=source_file)
        finally:
            workbook.close()

        result["excel_path"] = str(excel_path)
        result["sheet_name"] = _EXPECTED_SHEET
        return result

    def import_rows(
        self, rows: list[dict] | Iterator[dict], source_file: str | None = None
    ) -> dict[str, Any]:
        """从内存行导入（供单元测试使用），行格式与 Excel 表头一致。"""
        return self._import(iter(rows), source_file=source_file)

    def _import(
        self, row_iter: Iterator[dict], source_file: str | None = None
    ) -> dict[str, Any]:
        started = time.perf_counter()

        total = 0
        processed = 0
        reason_counter: Counter = Counter()
        skipped_samples: list[dict] = []

        before = self.count()
        with self._connect() as connection:
            batch: list[tuple] = []
            for row in row_iter:
                total += 1
                record, stats = self._clean_row(row)
                if record is None:
                    for reason in stats["reasons"]:
                        reason_counter[reason] += 1
                    if len(skipped_samples) < _MAX_SKIPPED_SAMPLES:
                        skipped_samples.append(
                            {
                                "reasons": stats["reasons"],
                                "trade_date_raw": stats["date_raw"],
                                "turnover_raw": stats["turnover_raw"],
                            }
                        )
                    continue
                processed += 1
                batch.append(
                    (record["trade_date"], record["turnover"], _UNIT, source_file)
                )
                if len(batch) >= _BATCH_SIZE:
                    connection.executemany(_UPSERT, batch)
                    batch.clear()
            if batch:
                connection.executemany(_UPSERT, batch)
        # with 块正常退出即提交；异常则由 sqlite3 连接上下文回滚并向上抛出

        after = self.count()
        inserted = after - before
        updated = processed - inserted
        skipped = total - processed

        return {
            "total_rows": total,
            "processed": processed,
            "inserted": inserted,
            "updated": updated,
            "skipped": skipped,
            "field_errors": dict(reason_counter),
            "skipped_samples": skipped_samples,
            "elapsed_seconds": round(time.perf_counter() - started, 3),
        }

    # ------------------------------------------------------------------ #
    # 查询 / 计数 / 完整性
    # ------------------------------------------------------------------ #
    def count(self) -> int:
        with self._connect() as connection:
            exists = connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name='commodity_futures_turnover'"
            ).fetchone()
            if not exists:
                return 0
            return connection.execute(
                "SELECT COUNT(*) FROM commodity_futures_turnover"
            ).fetchone()[0]

    def get_by_date(self, trade_date: str) -> dict | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM commodity_futures_turnover WHERE trade_date = ?",
                (trade_date,),
            ).fetchone()
        return dict(row) if row else None

    def query_series(
        self, start: str | None = None, end: str | None = None
    ) -> list[dict]:
        sql = (
            "SELECT trade_date, turnover, unit, source_file, "
            "imported_at, updated_at FROM commodity_futures_turnover"
        )
        conditions: list[str] = []
        params: list[Any] = []
        if start:
            conditions.append("trade_date >= ?")
            params.append(start)
        if end:
            conditions.append("trade_date <= ?")
            params.append(end)
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        sql += " ORDER BY trade_date"
        with self._connect() as connection:
            rows = connection.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def check_integrity(self) -> dict[str, Any]:
        with self._connect() as connection:
            total = connection.execute(
                "SELECT COUNT(*) FROM commodity_futures_turnover"
            ).fetchone()[0]
            duplicate_date = connection.execute(
                "SELECT COUNT(*) FROM ("
                "SELECT trade_date FROM commodity_futures_turnover "
                "GROUP BY trade_date HAVING COUNT(*) > 1)"
            ).fetchone()[0]
            null_date = connection.execute(
                "SELECT COUNT(*) FROM commodity_futures_turnover "
                "WHERE trade_date IS NULL OR trade_date = ''"
            ).fetchone()[0]
            null_turnover = connection.execute(
                "SELECT COUNT(*) FROM commodity_futures_turnover WHERE turnover IS NULL"
            ).fetchone()[0]
            negative_turnover = connection.execute(
                "SELECT COUNT(*) FROM commodity_futures_turnover WHERE turnover < 0"
            ).fetchone()[0]
            unit_mismatch = connection.execute(
                "SELECT COUNT(*) FROM commodity_futures_turnover "
                "WHERE unit IS NULL OR unit != '万亿元'"
            ).fetchone()[0]
            min_date = connection.execute(
                "SELECT MIN(trade_date) FROM commodity_futures_turnover"
            ).fetchone()[0]
            max_date = connection.execute(
                "SELECT MAX(trade_date) FROM commodity_futures_turnover"
            ).fetchone()[0]
            min_turnover = connection.execute(
                "SELECT MIN(turnover) FROM commodity_futures_turnover"
            ).fetchone()[0]
            max_turnover = connection.execute(
                "SELECT MAX(turnover) FROM commodity_futures_turnover"
            ).fetchone()[0]
        return {
            "total_rows": total,
            "duplicate_trade_date": duplicate_date,
            "null_trade_date": null_date,
            "null_turnover": null_turnover,
            "negative_turnover": negative_turnover,
            "unit_mismatch": unit_mismatch,
            "min_trade_date": min_date,
            "max_trade_date": max_date,
            "min_turnover": min_turnover,
            "max_turnover": max_turnover,
        }
