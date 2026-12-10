"""预警规则测试：阈值分级、冷却与状态切换。"""
from __future__ import annotations

from app.pipeline.alerts import (
    ALERT_COOLDOWN_BARS,
    evaluate_asset_alerts,
    evaluate_state_shift,
)

DATE = "2026-04-30"


def _features(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "ret_1d": 0.0,
        "vol_20": 0.12,
        "vol_pct_120": 50.0,
        "vol_samples": 120,
        "drawdown_60": -0.02,
    }
    base.update(overrides)
    return base


def test_price_move_levels():
    warning = evaluate_asset_alerts("沪深300", _features(ret_1d=0.031), DATE, 0, {})
    assert [item["rule"] for item in warning] == ["PRICE_MOVE"]
    assert warning[0]["level"] == "warning"
    assert "上涨" in str(warning[0]["message"])

    high = evaluate_asset_alerts("沪深300", _features(ret_1d=-0.052), DATE, 0, {})
    assert high[0]["level"] == "high"
    assert "下跌" in str(high[0]["message"])

    assert evaluate_asset_alerts("沪深300", _features(ret_1d=0.01), DATE, 0, {}) == []


def test_vol_spike_levels_and_sample_guard():
    warning = evaluate_asset_alerts("沪深300", _features(vol_pct_120=91.0), DATE, 0, {})
    assert warning[0]["rule"] == "VOL_SPIKE"
    assert warning[0]["level"] == "warning"

    high = evaluate_asset_alerts("沪深300", _features(vol_pct_120=98.0), DATE, 0, {})
    assert high[0]["level"] == "high"

    guarded = evaluate_asset_alerts(
        "沪深300", _features(vol_pct_120=98.0, vol_samples=20), DATE, 0, {}
    )
    assert guarded == []


def test_drawdown_levels():
    warning = evaluate_asset_alerts("沪深300", _features(drawdown_60=-0.11), DATE, 0, {})
    assert warning[0]["rule"] == "DRAWDOWN"
    assert warning[0]["level"] == "warning"

    high = evaluate_asset_alerts("沪深300", _features(drawdown_60=-0.21), DATE, 0, {})
    assert high[0]["level"] == "high"


def test_cooldown_uses_bar_index():
    last_fired: dict[str, int] = {}
    first = evaluate_asset_alerts("沪深300", _features(ret_1d=0.06), DATE, 0, last_fired)
    assert len(first) == 1
    blocked = evaluate_asset_alerts("沪深300", _features(ret_1d=0.06), DATE, ALERT_COOLDOWN_BARS - 1, last_fired)
    assert blocked == []
    fired_again = evaluate_asset_alerts(
        "沪深300", _features(ret_1d=0.06), DATE, ALERT_COOLDOWN_BARS, last_fired
    )
    assert len(fired_again) == 1
    # 冷却按资产隔离
    other = evaluate_asset_alerts("中证500", _features(ret_1d=0.06), DATE, 1, last_fired)
    assert len(other) == 1


def test_state_shift_alert():
    last_fired: dict[str, int] = {}
    shift = evaluate_state_shift("bull_low_vol", "bear_high_vol", DATE, 10, last_fired)
    assert shift is not None
    assert shift["level"] == "high"
    assert shift["scope"] == "MARKET"
    assert shift["rule"] == "STATE_SHIFT"
    assert "下行 · 高波动" in str(shift["message"])

    normal = evaluate_state_shift(
        "range_low_vol", "range_mid_vol", DATE, 20, last_fired
    )
    assert normal is not None
    assert normal["level"] == "warning"

    assert evaluate_state_shift("bull_low_vol", "bull_low_vol", DATE, 30, last_fired) is None
    # 进入/离开 mixed 属于「无一致状态」，不作为状态切换预警
    assert evaluate_state_shift("bull_low_vol", "mixed", DATE, 40, last_fired) is None
    assert evaluate_state_shift("mixed", "bear_high_vol", DATE, 50, last_fired) is None
    # 状态切换同样受 5 个交易日的冷却约束（bar 21 距 bar 20 不足 5）
    assert evaluate_state_shift("range_mid_vol", "bear_high_vol", DATE, 21, last_fired) is None
