"""特征计算单元测试：窗口、分位与数据不足时的兜底。"""
from __future__ import annotations

import math

import pytest

from app.pipeline.features import (
    MIN_VOL_SAMPLES,
    annualized_volatility,
    compute_asset_features,
    daily_returns,
    drawdown,
    market_breadth,
    moving_average,
    pct_change,
    percentile_rank,
    rolling_volatility,
)


def test_pct_change_windows():
    prices = [100.0, 101.0, 102.0, 103.0, 104.0, 105.0]
    assert pct_change(prices, 1) == pytest.approx(105.0 / 104.0 - 1)
    assert pct_change(prices, 5) == pytest.approx(0.05)
    assert pct_change(prices, 6) is None
    assert pct_change([1.0], 1) is None


def test_daily_returns_skips_zero_base():
    assert daily_returns([0.0, 10.0, 11.0]) == [pytest.approx(0.1)]


def test_rolling_volatility_constant_growth_is_zero():
    prices = [100.0 * (1.01**index) for index in range(30)]
    series = rolling_volatility(daily_returns(prices), 20)
    assert len(series) == 10
    assert series[-1] == pytest.approx(0.0, abs=1e-6)
    assert annualized_volatility(daily_returns(prices), 20) == pytest.approx(0.0, abs=1e-6)


def test_rolling_volatility_annualizes():
    returns = [0.01, -0.01] * 10
    volatility = annualized_volatility(returns, 20)
    assert volatility is not None
    assert volatility == pytest.approx(0.01 * math.sqrt(20 / 19) * math.sqrt(252), rel=1e-6)


def test_percentile_rank_and_insufficient_samples():
    assert percentile_rank([1.0, 2.0, 3.0], 2.0) == pytest.approx(66.6667, rel=1e-4)
    assert percentile_rank([], 1.0) is None

    prices = [100.0 + index for index in range(40)]
    features = compute_asset_features(prices)
    assert features["vol_20"] is not None
    assert features["vol_samples"] == 40 - 20
    assert features["vol_samples"] < MIN_VOL_SAMPLES
    assert features["vol_pct_120"] is None


def test_compute_asset_features_full_window():
    prices = [100.0 + index * 0.5 for index in range(200)]
    features = compute_asset_features(prices)
    assert features["vol_samples"] == 120
    assert features["vol_pct_120"] is not None
    assert 0 <= float(features["vol_pct_120"]) <= 100
    assert features["ret_20d"] is not None
    assert features["ma_gap_20"] is not None
    assert features["drawdown_60"] is not None


def test_moving_average_and_drawdown():
    assert moving_average([1.0, 2.0, 3.0], 2) == pytest.approx(2.5)
    assert moving_average([1.0], 2) is None
    values = [100.0] * 59 + [80.0]
    assert drawdown(values, 60) == pytest.approx(-0.2)


def test_market_breadth():
    prices_up = [100.0] * 20 + [110.0]
    prices_down = [100.0] * 20 + [90.0]
    assert market_breadth({"a": prices_up, "b": prices_down}) == pytest.approx(0.5)
    assert market_breadth({"a": [100.0]}) is None
