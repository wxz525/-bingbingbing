"""市场状态识别测试：阈值、单资产标签与核心资产共识。"""
from __future__ import annotations

from app.pipeline.regime import (
    aggregate_market,
    asset_state,
    classify_trend,
    classify_volatility,
)

CORE = ["A", "B", "C", "D", "E", "F"]


def _state(trend: str, vol: str) -> dict[str, object]:
    return {"trend": trend, "vol_bucket": vol, "label": f"{trend}_{vol}_vol"}


def test_classify_trend_thresholds():
    assert classify_trend(0.03) == "bull"
    assert classify_trend(0.029) == "range"
    assert classify_trend(-0.03) == "bear"
    assert classify_trend(None) is None


def test_classify_volatility_thresholds():
    assert classify_volatility(80.0) == "high"
    assert classify_volatility(79.9) == "mid"
    assert classify_volatility(40.0) == "low"
    assert classify_volatility(None) is None


def test_asset_state_label():
    state = asset_state({"ret_20d": 0.05, "vol_pct_120": 92.0})
    assert state == {
        "trend": "bull",
        "vol_bucket": "high",
        "label": "bull_high_vol",
        "label_text": "上行 · 高波动（追高风险）",
    }
    assert asset_state({"ret_20d": 0.05, "vol_pct_120": None}) is None
    assert asset_state({"ret_20d": None, "vol_pct_120": 50.0}) is None


def test_aggregate_market_consensus():
    states = {name: _state("bull", "low") for name in CORE[:4]}
    states.update({name: _state("range", "mid") for name in CORE[4:]})
    market = aggregate_market(states, CORE, breadth_20=0.65)
    assert market["label"] == "bull_low_vol"
    assert market["trend"] == "bull"
    assert market["vol_bucket"] == "low"
    assert market["consensus"] == 4
    assert market["required"] == 4
    assert market["confidence"] == round(4 / 6, 4)
    assert market["breadth_20"] == 0.65
    assert market["votes"] == {"trend": {"bull": 4, "range": 2}, "vol": {"low": 4, "mid": 2}}


def test_aggregate_market_mixed_when_split():
    states = {name: _state("bull", "low") for name in CORE[:3]}
    states.update({name: _state("bear", "high") for name in CORE[3:]})
    market = aggregate_market(states, CORE)
    assert market["label"] == "mixed"
    assert market["trend"] == "mixed"
    assert market["consensus"] == 3
    assert market["required"] == 4


def test_aggregate_market_uses_median_vol_bucket():
    # 趋势 6/6 一致（上行），波动档位按中位数取高（3 低 + 3 高 → 上中位数）
    states = {name: _state("bull", "low") for name in CORE[:3]}
    states.update({name: _state("bull", "high") for name in CORE[3:]})
    market = aggregate_market(states, CORE)
    assert market["label"] == "bull_high_vol"
    assert market["vol_bucket"] == "high"
    assert market["confidence"] == 1.0
    assert market["consensus"] == 6


def test_aggregate_market_ignores_missing_core_assets():
    states = {"A": _state("range", "mid"), "B": _state("range", "mid")}
    market = aggregate_market(states, CORE)
    assert market["core_count"] == 2
    assert market["required"] == 2
    assert market["label"] == "range_mid_vol"

    empty = aggregate_market({}, CORE)
    assert empty["label"] == "mixed"
    assert empty["core_count"] == 0
    assert empty["confidence"] == 0.0
