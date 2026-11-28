"""data_cleaning 模块的单元测试。

覆盖：数值/整数安全转换、日期/时间戳解析、文本清理、CSV 编码探测、Excel 读取。
"""
from __future__ import annotations

import math
from datetime import date, datetime
from pathlib import Path

import openpyxl
import pytest

from app.data_cleaning import (
    clean_text,
    parse_date,
    parse_datetime,
    read_csv_auto,
    read_excel_sheets,
    safe_float,
    safe_int,
)

# 2023-01-01 00:00:00 UTC（已知 epoch 值）
UNIX_SECONDS = 1_672_531_200
UNIX_MILLIS = 1_672_531_200_000

# 项目数据目录（backend/tests -> backend -> 项目根 -> data）
DATA_DIR = Path(__file__).resolve().parents[2] / "data"


# --------------------------------------------------------------------------- #
# safe_float / safe_int
# --------------------------------------------------------------------------- #
def test_safe_float_normal():
    assert safe_float("3.14") == pytest.approx(3.14)
    assert safe_float(3) == 3.0
    assert safe_float(0) == 0.0
    assert safe_float("-1.5") == pytest.approx(-1.5)


def test_safe_float_invalid():
    assert safe_float(None) is None
    assert safe_float("") is None
    assert safe_float("   ") is None
    assert safe_float("abc") is None
    assert safe_float(float("nan")) is None
    assert safe_float(float("inf")) is None


def test_safe_int():
    assert safe_int("3") == 3
    assert safe_int("3.0") == 3
    assert safe_int("3.7") == 3
    assert safe_int(3.9) == 3
    assert safe_int(None) is None
    assert safe_int("") is None
    assert safe_int("abc") is None
    assert safe_int(float("nan")) is None


# --------------------------------------------------------------------------- #
# parse_date / parse_datetime
# --------------------------------------------------------------------------- #
def test_parse_date_iso():
    assert parse_date("2023-08-31") == date(2023, 8, 31)
    assert parse_date("2023/08/31") == date(2023, 8, 31)


def test_parse_date_from_datetime_object():
    # Excel 日期单元格（openpyxl/pandas）返回 datetime 对象
    assert parse_date(datetime(2023, 8, 31, 12, 0, 0)) == date(2023, 8, 31)
    assert parse_date(date(2023, 8, 31)) == date(2023, 8, 31)


def test_parse_date_unix_seconds_and_millis():
    assert parse_date(UNIX_SECONDS) == date(2023, 1, 1)
    assert parse_date(UNIX_MILLIS) == date(2023, 1, 1)
    # 字符串形式的数字时间戳
    assert parse_date(str(UNIX_SECONDS)) == date(2023, 1, 1)


def test_parse_datetime_unix():
    assert parse_datetime(UNIX_SECONDS) == datetime(2023, 1, 1, 0, 0, 0)
    assert parse_datetime(UNIX_MILLIS) == datetime(2023, 1, 1, 0, 0, 0)


def test_parse_date_unparseable_returns_none():
    # 关键：解析失败必须返回 None，绝不能产生 1970-01-01
    assert parse_date("not a date") is None
    assert parse_date("") is None
    assert parse_date(None) is None
    assert parse_date("2023-13-99") is None
    # Twitter 时间解析失败场景（空/异常值）
    assert parse_date("") is not date(1970, 1, 1)
    assert parse_date("garbage") is not date(1970, 1, 1)


def test_parse_datetime_unparseable_returns_none():
    assert parse_datetime("garbage") is None
    assert parse_datetime(None) is None
    assert parse_datetime("") is None


# --------------------------------------------------------------------------- #
# clean_text
# --------------------------------------------------------------------------- #
def test_clean_text_empty():
    assert clean_text(None) == ""
    assert clean_text("") == ""
    assert clean_text("   ") == ""
    assert clean_text(float("nan")) == ""


def test_clean_text_whitespace_and_special():
    assert clean_text("  hello   world  ") == "hello world"
    # 不换行空格 \xa0 与全角空格 \u3000 都折叠为普通空格
    assert clean_text("hello\xa0world") == "hello world"
    assert clean_text("hello\u3000world") == "hello world"
    assert clean_text("a\n\tb") == "a b"


# --------------------------------------------------------------------------- #
# read_csv_auto
# --------------------------------------------------------------------------- #
def test_read_csv_auto_utf8_bom(tmp_path):
    path = tmp_path / "bom.csv"
    path.write_text("\ufeffname,value\n沪深300,100.5\n", encoding="utf-8")
    rows = read_csv_auto(path)
    assert rows == [{"name": "沪深300", "value": "100.5"}]


def test_read_csv_auto_gbk(tmp_path):
    path = tmp_path / "gbk.csv"
    path.write_bytes("名称,值\n沪深300,1.5\n".encode("gbk"))
    rows = read_csv_auto(path)
    assert rows == [{"名称": "沪深300", "值": "1.5"}]


# --------------------------------------------------------------------------- #
# read_excel_sheets
# --------------------------------------------------------------------------- #
def test_read_excel_sheets_multiple_sheets(tmp_path):
    path = tmp_path / "multi.xlsx"
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "SheetA"
    ws1.append(["name", "value"])
    ws1.append(["a", 1])
    ws2 = wb.create_sheet("SheetB")
    ws2.append(["name", "value"])
    ws2.append(["b", 2])
    wb.save(path)

    sheets = read_excel_sheets(path)
    assert set(sheets.keys()) == {"SheetA", "SheetB"}
    assert sheets["SheetA"] == [{"name": "a", "value": 1}]
    assert sheets["SheetB"] == [{"name": "b", "value": 2}]


# --------------------------------------------------------------------------- #
# 真实 Excel 文件读取验证
# --------------------------------------------------------------------------- #
def test_read_excel_indicator_real():
    sheets = read_excel_sheets(DATA_DIR / "指标集1_数据.xlsx")
    # 31 个 Sheet，名称 X01..X31
    assert len(sheets) == 31
    assert set(sheets) == {f"X{i:02d}" for i in range(1, 32)}
    # 表头以“日期”开头
    first_rows = sheets["X01"]
    assert first_rows and "日期" in first_rows[0]
    # 日期单元格解析为 datetime 对象
    assert isinstance(first_rows[0]["日期"], datetime)
    # 总数据行数合理（宽表约 10.4 万行）
    total = sum(len(rows) for rows in sheets.values())
    assert 100_000 <= total <= 110_000


def test_read_excel_calendar_real():
    sheets = read_excel_sheets(DATA_DIR / "日历数据.xlsx")
    assert list(sheets) == ["Sheet1"]
    rows = sheets["Sheet1"]
    assert 180_000 <= len(rows) <= 190_000
    header = {
        "IndicatorName",
        "OccurDate",
        "OccurTime",
        "HomeCountry",
        "IndicatorFormer",
        "IndicatorForecast",
        "IndicatorFact",
    }
    assert set(rows[0].keys()) == header
    # OccurDate 在此文件里是文本日期，应能经 parse_date 解析
    assert parse_date(rows[0]["OccurDate"]) == date(2012, 1, 2)
    # 空单元格以 None 返回
    assert rows[0]["IndicatorForecast"] is None


def test_read_excel_wechat_real():
    sheets = read_excel_sheets(DATA_DIR / "公众号.xlsx")
    assert list(sheets) == ["公众号"]
    rows = sheets["公众号"]
    assert 7_000 <= len(rows) <= 7_500
    assert set(rows[0].keys()) == {"日期", "链接", "文章标题", "相关方"}
    # 日期单元格解析为 datetime 对象
    assert isinstance(rows[0]["日期"], datetime)
