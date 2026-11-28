"""统一数据清洗模块。

从 data-etl/scripts/common/etl_utils.py 提炼而来，去掉 pandas / MySQL / ClickHouse
依赖，仅使用标准库，供后端 Repository 直接导入复用，避免出现多套互相矛盾的实现。

与原 etl_utils 的差异（有意为之）：
- parse_date / parse_datetime 用标准库实现，解析失败一律返回 None，绝不生成 1970-01-01 兜底。
- 显式支持 Unix 秒级（10 位）与毫秒级（13 位）时间戳。
- read_csv_auto / read_excel_sheets 返回 list[dict]（而非 pandas.DataFrame）。
- 时间戳按 UTC 解析（调用方如需北京时间请自行 +8h）。
"""
from __future__ import annotations

import csv
import math
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Optional

_WS_RE = re.compile(r"\s+")
_INT_STR_RE = re.compile(r"[+-]?\d+")

# 非 ISO 的常见日期时间格式，作为 fromisoformat 之外的兜底
_DATETIME_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y/%m/%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y/%m/%d %H:%M",
    "%Y-%m-%d",
    "%Y/%m/%d",
)


def safe_float(value: Any) -> Optional[float]:
    """安全转换浮点数；None、空串、NaN、Inf、非数值一律返回 None。"""
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def safe_int(value: Any) -> Optional[int]:
    """安全转换整数；兼容空值、空串与带小数的数字（向下取整）。"""
    result = safe_float(value)
    return int(result) if result is not None else None


def clean_text(value: Any) -> str:
    """清理文本：None/NaN 返回空串，其余转字符串后折叠连续空白为单个空格并去首尾空白。"""
    if value is None:
        return ""
    if isinstance(value, float) and not math.isfinite(value):
        return ""
    return _WS_RE.sub(" ", str(value)).strip()


def _from_unix(value: float) -> Optional[datetime]:
    """按位数识别 Unix 秒/毫秒时间戳，返回 naive UTC datetime，否则 None。"""
    if not math.isfinite(value):
        return None
    if 1_000_000_000_000 <= value <= 9_999_999_999_999:  # 毫秒
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc).replace(tzinfo=None)
    if 1_000_000_000 <= value <= 9_999_999_999:  # 秒
        return datetime.fromtimestamp(value, tz=timezone.utc).replace(tzinfo=None)
    return None


def _from_string(text: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        pass
    for fmt in _DATETIME_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    # 纯数字字符串（如 "1693471076"）按 Unix 时间戳处理
    if _INT_STR_RE.fullmatch(text) and len(text.lstrip("+-")) >= 10:
        return _from_unix(float(text))
    return None


def parse_datetime(value: Any) -> Optional[datetime]:
    """统一解析日期时间，失败返回 None（不生成 1970-01-01）。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return _from_unix(float(value))
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        return _from_string(text)
    return None


def parse_date(value: Any) -> Optional[date]:
    """统一解析日期，失败返回 None。"""
    result = parse_datetime(value)
    return result.date() if result is not None else None


def read_csv_auto(path: str | Path, encoding: str | None = None, **kwargs: Any) -> list[dict]:
    """读取带表头的 CSV，自动探测 utf-8-sig / utf-8 / gbk，返回 list[dict]。"""
    encodings: tuple[str, ...] = (encoding,) if encoding else ("utf-8-sig", "utf-8", "gbk")
    last_err: Optional[Exception] = None
    for enc in encodings:
        try:
            with open(path, "r", encoding=enc, newline="") as handle:
                return [dict(row) for row in csv.DictReader(handle, **kwargs)]
        except UnicodeDecodeError as exc:
            last_err = exc
            continue
    raise RuntimeError(f"无法解码 CSV: {path}，最后错误: {last_err}")


def read_excel_sheets(path: str | Path) -> dict[str, list[dict]]:
    """读取 xlsx 全部 Sheet，返回 {sheet_name: [行 dict]}；日期单元格以 datetime 返回。"""
    try:
        import openpyxl
    except ImportError as exc:  # pragma: no cover - 依赖缺失时给出明确提示
        raise ImportError("读取 Excel 需要 openpyxl，请先执行：pip install openpyxl") from exc

    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    result: dict[str, list[dict]] = {}
    try:
        for sheet in workbook.worksheets:
            rows = sheet.iter_rows(values_only=True)
            header = next(rows, None)
            if header is None:
                result[sheet.title] = []
                continue
            keys = [clean_text(cell) if cell is not None else "" for cell in header]
            result[sheet.title] = [dict(zip(keys, row)) for row in rows]
    finally:
        workbook.close()
    return result


def wide_to_long(
    rows: list[dict],
    sheet_code: str,
    date_column: str = "日期",
) -> dict:
    """宽表转长表（纯内存转换，不落库、不修改原始数据）。

    rows: list[dict]，每个 dict 以列名为键（read_excel_sheets 的输出形式）。
    sheet_code: 该 Sheet 的标识（如 "X01"）。
    date_column: 日期列名，其余列均视为指标列。

    转换规则：
    - 日期统一为 YYYY-MM-DD；无效日期跳过该行并计入 invalid_date_count。
    - 每个指标列转为一条记录，输出 {sheet_code, seq_name, trade_date, value}。
    - 空值跳过并计入 null_count，不填充为 0。
    - 非数值值跳过并计入 non_numeric_count，同时保留样例，不静默丢弃。
    - 同一 Sheet 内 (seq_name, trade_date) 重复记录被识别并计入 duplicate_count，
      保留全部记录、不静默覆盖。

    返回 {"records": [...], "stats": {...}}。
    """
    records: list[dict] = []
    indicator_columns: list[str] = []
    if rows:
        indicator_columns = [key for key in rows[0].keys() if key != date_column]

    null_count = 0
    invalid_date_count = 0
    non_numeric_count = 0
    duplicate_count = 0
    seen: set[tuple[str, str]] = set()
    non_numeric_samples: list[tuple[str, str, Any]] = []
    duplicate_samples: list[tuple[str, str]] = []

    for row in rows:
        parsed = parse_date(row.get(date_column))
        if parsed is None:
            invalid_date_count += 1
            continue
        trade_date = parsed.isoformat()
        for column in indicator_columns:
            value = row.get(column)
            if value is None or (isinstance(value, str) and not value.strip()):
                null_count += 1
                continue
            number = safe_float(value)
            if number is None:
                non_numeric_count += 1
                if len(non_numeric_samples) < 20:
                    non_numeric_samples.append((column, trade_date, value))
                continue
            key = (column, trade_date)
            if key in seen:
                duplicate_count += 1
                if len(duplicate_samples) < 20:
                    duplicate_samples.append(key)
            else:
                seen.add(key)
            records.append(
                {
                    "sheet_code": sheet_code,
                    "seq_name": column,
                    "trade_date": trade_date,
                    "value": number,
                }
            )

    return {
        "records": records,
        "stats": {
            "sheet_code": sheet_code,
            "input_rows": len(rows),
            "indicator_columns": indicator_columns,
            "indicator_column_count": len(indicator_columns),
            "valid_records": len(records),
            "null_count": null_count,
            "invalid_date_count": invalid_date_count,
            "non_numeric_count": non_numeric_count,
            "duplicate_count": duplicate_count,
            "non_numeric_samples": non_numeric_samples,
            "duplicate_samples": duplicate_samples,
        },
    }
