"""数值解析、预期差比较与时间戳校验测试。"""
from __future__ import annotations

import pytest

from app.annotation.numeric import (
    compare_values,
    indicator_polarity,
    is_revision,
    normalize_timestamp,
    parse_metric,
    resolve_values,
)
from app.annotation.tagger import rule_suggest


# ------------------------------------------------------------------ 数值解析
@pytest.mark.parametrize(
    "raw,value,kind",
    [
        ("3.5", 3.5, "numeric"),
        ("3.5%", 3.5, "numeric"),
        ("3.5％", 3.5, "numeric"),
        ("-0.2", -0.2, "numeric"),
        ("3.5(前值修正)", 3.5, "numeric"),
        ("1.2-1.5", None, "range"),
        ("-0.3~0.1", None, "range"),
        ("未公布", None, "missing"),
        ("", None, "empty"),
        (None, None, "empty"),
        ("abc", None, "malformed"),
    ],
)
def test_parse_metric(raw, value, kind):
    parsed = parse_metric(raw)
    assert parsed["kind"] == kind
    if value is not None:
        assert parsed["value"] == pytest.approx(value)


def test_parse_metric_percent_and_unit():
    assert parse_metric("3.5%")["percent"] is True
    assert parse_metric("1.2万亿")["unit"] == "万亿"
    assert parse_metric("25bp")["unit"] == "bp"
    assert parse_metric("3.5(前值修正)")["revised"] is True


# ------------------------------------------------------------------ 预期差
def test_compare_values_precision_tolerance():
    # 浮点精度误差不应被判定为“高于预期”
    assert compare_values(3.5, 3.5000000001) == "in_line"
    assert compare_values(3.5, 3.4) == "above"
    assert compare_values(3.4, 3.5) == "below"
    assert compare_values(None, 3.0) == "no_forecast"
    assert compare_values(3.0, None) == "no_forecast"
    assert compare_values(None, None) == "no_forecast"


def test_resolve_values_prefers_numeric_then_raw():
    assert resolve_values({"indicator_fact": 3.5, "indicator_forecast": 3.0}) == (3.5, 3.0)
    assert resolve_values({"fact_raw": "3.5%", "forecast_raw": "3.0%"}) == (3.5, 3.0)
    # 区间值不可比较
    assert resolve_values({"fact_raw": "1.2-1.5", "forecast_raw": "1.3"}) == (None, 1.3)


def test_unit_scale_allows_cross_unit_comparison():
    """1.2 万亿 与 12000 亿 应视为相等，百分比不做数量级缩放。"""
    assert compare_values(*resolve_values({"fact_raw": "1.2万亿", "forecast_raw": "12000亿"})) == "in_line"
    assert compare_values(*resolve_values({"fact_raw": "1.3万亿", "forecast_raw": "12000亿"})) == "above"
    assert parse_metric("3.5%")["scale"] == 1.0
    assert parse_metric("2500亿")["normalized"] == pytest.approx(2.5e11)


# ------------------------------------------------------------------ 反向指标
def test_indicator_polarity():
    assert indicator_polarity("美国12月失业率") == -1
    assert indicator_polarity("美国初请失业金人数") == -1
    assert indicator_polarity("中国12月CPI数据") == 1
    assert indicator_polarity("中国12月PMI") == 1


def test_reverse_indicator_rule_flips_meaning():
    """失业率高于预期 = 增长承压，不能判成增长改善。"""
    suggestion = rule_suggest({
        "indicator_name": "美国12月失业率",
        "indicator_fact": 4.5,
        "indicator_forecast": 4.0,
    })
    assert suggestion["sentiment"] == "uncertain"
    assert "growth_down" in suggestion["macro_meaning"]
    assert "growth_up" not in suggestion["macro_meaning"]
    assert suggestion["evidence"]["numeric"]["polarity"] == -1


def test_is_revision():
    assert is_revision({"former_raw": "3.2(修正)"}) is True
    assert is_revision({"indicator_name": "CPI 前值修订"}) is True
    assert is_revision({"former_raw": "3.2"}) is False


# ------------------------------------------------------------------ 时间戳
@pytest.mark.parametrize(
    "raw,expected",
    [
        ("2024-01-02 09:00:00", "2024-01-02T09:00:00"),
        ("2024-01-02T09:00", "2024-01-02T09:00:00"),
        ("2024-01-02", "2024-01-02T00:00:00"),
        ("2024-13-02", None),
        ("2024-02-30T10:00:00", None),
        ("2024/01/02", None),
        ("", None),
        (None, None),
    ],
)
def test_normalize_timestamp(raw, expected):
    assert normalize_timestamp(raw) == expected


def test_rule_suggest_sentiment_uses_raw_text():
    """只有原始文本（未清洗为数值）时仍能推导宏观含义与利好利空建议。"""
    suggestion = rule_suggest({
        "indicator_name": "中国12月CPI数据",
        "fact_raw": "3.5%",
        "forecast_raw": "3.0%",
    })
    assert suggestion["sentiment"] == "negative"
    assert suggestion["evidence"]["inputs"]["fact"] == 3.5
