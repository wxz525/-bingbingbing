"""市场行情数据导入脚本：将 39 个资产 CSV 与 Wind 代码对照表导入 SQLite。

幂等：重复执行不会产生重复记录（asset_meta / wind_code_mapping / market_series
均使用主键冲突更新）。每个文件记录 SHA-256 哈希与逐文件统计。

用法：
    python -m app.scripts.import_market --db <db路径> [--data-dir <行情目录>]
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import sqlite3
from datetime import datetime
from pathlib import Path

from app.config import get_settings
from app.market_repository import MarketDataRepository

MAPPING_FILE_NAME = "代码对照.csv"


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_points(path: Path) -> tuple[list[tuple[str, float]], int, int, list[str]]:
    """解析资产 CSV，返回 (有效点, 原始行数, 跳过数, 跳过样例)。"""
    points: list[tuple[str, float]] = []
    raw_count = 0
    skipped = 0
    samples: list[str] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader, None)
        if not header or len(header) < 2:
            return points, raw_count, skipped, [f"表头缺失或列数不足: {header}"]
        for row in reader:
            if len(row) < 2:
                skipped += 1
                _record_sample(samples, f"列数不足: {row}")
                continue
            raw_count += 1
            date_text = row[0].strip()
            value_text = row[1].strip()
            if not date_text or not value_text:
                skipped += 1
                _record_sample(samples, f"空日期或空值: {row}")
                continue
            try:
                value = float(value_text)
            except ValueError:
                skipped += 1
                _record_sample(samples, f"非法数值: {value_text!r}")
                continue
            try:
                datetime.strptime(date_text, "%Y-%m-%d")
            except ValueError:
                skipped += 1
                _record_sample(samples, f"非法日期: {date_text!r}")
                continue
            points.append((date_text, value))
    return points, raw_count, skipped, samples


def _record_sample(samples: list[str], text: str) -> None:
    if len(samples) < 5:
        samples.append(text)


def _upsert_meta(conn: sqlite3.Connection, row: dict[str, str]) -> None:
    conn.execute(
        """
        INSERT INTO asset_meta (name, category, field_type, trading_calendar, start_date, end_date, row_count, status, remark)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(name) DO UPDATE SET
            category = excluded.category,
            field_type = excluded.field_type,
            trading_calendar = excluded.trading_calendar,
            start_date = excluded.start_date,
            end_date = excluded.end_date,
            row_count = excluded.row_count,
            status = excluded.status,
            remark = excluded.remark
        """,
        (
            row["name"],
            row["category"],
            row["field"],
            row["calendar"],
            row["start"],
            row["end"],
            int(row["count"]) if row["count"] else 0,
            row["status"],
            row["remark"],
        ),
    )


def _upsert_wind(conn: sqlite3.Connection, name: str, wind_code: str) -> None:
    conn.execute(
        """
        INSERT INTO wind_code_mapping (name, wind_code)
        VALUES (?, ?)
        ON CONFLICT(name) DO UPDATE SET wind_code = excluded.wind_code
        """,
        (name, wind_code),
    )


def _log_import(
    conn: sqlite3.Connection,
    source_file: str,
    file_hash: str,
    raw_count: int,
    valid_count: int,
    imported_count: int,
    skipped_count: int,
    started_at: str,
    finished_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO import_log (source_file, file_hash, raw_count, valid_count, imported_count, skipped_count, started_at, finished_at, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'success')
        """,
        (source_file, file_hash, raw_count, valid_count, imported_count, skipped_count, started_at, finished_at),
    )


def import_market(db_path: Path, data_dir: Path) -> dict[str, object]:
    repository = MarketDataRepository(db_path)
    repository.init_schema()

    mapping_path = data_dir / MAPPING_FILE_NAME
    if not mapping_path.exists():
        raise FileNotFoundError(f"找不到代码对照文件: {mapping_path}")

    with mapping_path.open("r", encoding="utf-8-sig", newline="") as handle:
        mapping_rows = list(csv.DictReader(handle))

    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")

    file_stats: list[dict[str, object]] = []
    total_raw = 0
    total_imported = 0
    total_skipped = 0
    ok_asset_count = 0

    try:
        # 事务：成功自动 commit，异常自动 rollback
        with conn:
            # 1. 代码对照表完整落库（含 status=缺失 的资产）
            for row in mapping_rows:
                name = (row.get("名称") or "").strip()
                if not name:
                    continue
                category = (row.get("大类") or "").strip() or "其他"
                field = (row.get("字段") or "").strip() or "close"
                wind_code = (row.get("Wind代码") or "").strip()
                calendar = (row.get("交易日历") or "").strip()
                start = (row.get("起始") or "").strip()
                end = (row.get("结束") or "").strip()
                count = (row.get("条数") or "").strip()
                status = (row.get("状态") or "").strip() or "ok"
                remark = (row.get("备注") or "").strip()

                _upsert_meta(
                    conn,
                    {
                        "name": name,
                        "category": category,
                        "field": field,
                        "calendar": calendar,
                        "start": start,
                        "end": end,
                        "count": count,
                        "status": status,
                        "remark": remark,
                    },
                )
                _upsert_wind(conn, name, wind_code)

            # 2. 逐资产 CSV 导入时序数据
            for row in mapping_rows:
                name = (row.get("名称") or "").strip()
                status = (row.get("状态") or "").strip()
                if not name or status != "ok":
                    continue
                field = (row.get("字段") or "").strip() or "close"
                series_path = data_dir / f"{name}.csv"
                if not series_path.exists():
                    continue

                started_at = datetime.now().isoformat(timespec="seconds")
                points, raw_count, skipped, samples = parse_points(series_path)
                file_hash = sha256_of(series_path)

                conn.executemany(
                    """
                    INSERT INTO market_series (asset_name, trade_date, value, field_type)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(asset_name, trade_date) DO UPDATE SET
                        value = excluded.value,
                        field_type = excluded.field_type
                    """,
                    [(name, date_text, value, field) for date_text, value in points],
                )

                finished_at = datetime.now().isoformat(timespec="seconds")
                _log_import(conn, f"{name}.csv", file_hash, raw_count, len(points), len(points), skipped, started_at, finished_at)

                ok_asset_count += 1
                total_raw += raw_count
                total_imported += len(points)
                total_skipped += skipped
                file_stats.append(
                    {
                        "name": name,
                        "field": field,
                        "raw": raw_count,
                        "imported": len(points),
                        "skipped": skipped,
                        "samples": samples,
                    }
                )
    finally:
        conn.close()

    return {
        "ok_asset_count": ok_asset_count,
        "mapping_count": len(mapping_rows),
        "total_raw": total_raw,
        "total_imported": total_imported,
        "total_skipped": total_skipped,
        "files": file_stats,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="导入市场行情数据到 SQLite")
    parser.add_argument("--db", required=True, help="目标 SQLite 数据库路径")
    parser.add_argument("--data-dir", default=None, help="行情 CSV 目录（默认取配置 market_data_path）")
    args = parser.parse_args()

    db_path = Path(args.db)
    data_dir = Path(args.data_dir) if args.data_dir else get_settings().market_data_path

    result = import_market(db_path, data_dir)

    print(f"代码对照记录数: {result['mapping_count']}")
    print(f"成功导入资产数: {result['ok_asset_count']}")
    print(f"原始数据总行数: {result['total_raw']}")
    print(f"入库数据总行数: {result['total_imported']}")
    print(f"跳过记录总数:   {result['total_skipped']}")
    print("-" * 60)
    for item in result["files"]:  # type: ignore[union-attr]
        skipped = item["skipped"]  # type: ignore[index]
        name = item["name"]  # type: ignore[index]
        raw = item["raw"]  # type: ignore[index]
        imported = item["imported"]  # type: ignore[index]
        flag = "" if skipped == 0 else f"  [跳过 {skipped}]"
        print(f"{name}: 原始 {raw} -> 入库 {imported}{flag}")
        for sample in item["samples"]:  # type: ignore[index, union-attr]
            print(f"    - {sample}")


if __name__ == "__main__":
    main()
