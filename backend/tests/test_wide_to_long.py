"""wide_to_long 宽表转长表函数的单元测试。"""
from __future__ import annotations

from app.data_cleaning import wide_to_long


def test_wide_to_long_normal():
    rows = [
        {"日期": "2023-01-01", "序列1": 1.5, "序列2": 2.5},
        {"日期": "2023-01-02", "序列1": 3.0, "序列2": 4.0},
    ]
    result = wide_to_long(rows, "X01")
    records = result["records"]
    assert len(records) == 4
    assert records[0] == {
        "sheet_code": "X01",
        "seq_name": "序列1",
        "trade_date": "2023-01-01",
        "value": 1.5,
    }
    # 日期统一为 YYYY-MM-DD
    assert all(r["trade_date"] in ("2023-01-01", "2023-01-02") for r in records)
    assert result["stats"]["valid_records"] == 4
    assert result["stats"]["indicator_column_count"] == 2


def test_wide_to_long_null_not_zero():
    rows = [
        {"日期": "2023-01-01", "序列1": None, "序列2": 2.0},
    ]
    result = wide_to_long(rows, "X01")
    assert result["stats"]["null_count"] == 1
    assert result["stats"]["valid_records"] == 1
    # 空值不转成 0，也不生成记录
    assert all(r["seq_name"] != "序列1" for r in result["records"])
    assert result["records"][0]["value"] == 2.0


def test_wide_to_long_non_numeric_reported():
    rows = [
        {"日期": "2023-01-01", "序列1": "1.5%", "序列2": 2.0},
    ]
    result = wide_to_long(rows, "X01")
    assert result["stats"]["non_numeric_count"] == 1
    assert result["stats"]["valid_records"] == 1
    # 非数值不静默丢弃：保留样例供报告
    assert result["stats"]["non_numeric_samples"][0][2] == "1.5%"
    assert all(r["seq_name"] != "序列1" for r in result["records"])


def test_wide_to_long_invalid_date():
    rows = [
        {"日期": "not-a-date", "序列1": 1.0},
        {"日期": "2023-01-01", "序列1": 2.0},
    ]
    result = wide_to_long(rows, "X01")
    assert result["stats"]["invalid_date_count"] == 1
    assert result["stats"]["valid_records"] == 1
    # 无效日期不生成记录
    assert all(r["trade_date"] == "2023-01-01" for r in result["records"])


def test_wide_to_long_duplicate_date():
    rows = [
        {"日期": "2023-01-01", "序列1": 1.0},
        {"日期": "2023-01-01", "序列1": 2.0},
    ]
    result = wide_to_long(rows, "X01")
    assert result["stats"]["duplicate_count"] == 1
    # 不静默覆盖：重复记录仍保留，同时被识别
    seq1 = [r for r in result["records"] if r["seq_name"] == "序列1"]
    assert len(seq1) == 2


def test_wide_to_long_duplicate_indicator_column_name():
    # 说明：宽表为 dict 形式时，同名列会被 read_excel_sheets 折叠（后值覆盖前值），
    # 因此真正的"重复列名"在进入本函数前已坍缩。此处模拟折叠后同一 seq_name
    # 在同一日期产生两条记录的情况，验证其能被识别、不静默覆盖。
    rows = [
        {"日期": "2023-01-01", "序列1": 1.0},
        {"日期": "2023-01-01", "序列1": 2.0},
    ]
    result = wide_to_long(rows, "X01")
    assert result["stats"]["duplicate_count"] == 1
    assert len(result["records"]) == 2


def test_wide_to_long_same_seq_name_across_sheets():
    rows_a = [{"日期": "2023-01-01", "序列1": 1.0}]
    rows_b = [{"日期": "2023-01-01", "序列1": 2.0}]
    result_a = wide_to_long(rows_a, "X01")
    result_b = wide_to_long(rows_b, "X02")
    # 不同 Sheet 的相同指标名互不干扰，靠 sheet_code 区分，且各自无重复
    assert result_a["records"][0]["sheet_code"] == "X01"
    assert result_b["records"][0]["sheet_code"] == "X02"
    assert result_a["stats"]["duplicate_count"] == 0
    assert result_b["stats"]["duplicate_count"] == 0
