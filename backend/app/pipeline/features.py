"""特征计算：纯函数，输入一条价格序列，输出可 JSON 序列化的特征字典。

全部特征只依赖当日及之前的数据（不使用未来数据）。窗口长度固定如下：
- ret_1d / ret_5d / ret_20d：最近 1 / 5 / 20 个交易日收益率
- vol_20：最近 20 个交易日收益率标准差，按 √252 年化
- vol_pct_120：当前 vol_20 在最近 120 个 vol_20 观测中的分位（0-100）
- ma_gap_20：最新价相对 20 日均线的偏离度
- drawdown_60：最新价相对最近 60 日最高价的回撤
"""
from __future__ import annotations

import math
from collections.abc import Sequence

TRADING_DAYS_PER_YEAR = 252.0
VOL_WINDOW = 20
VOL_PERCENTILE_WINDOW = 120
MA_WINDOW = 20
DRAWDOWN_WINDOW = 60
# vol_pct_120 至少需要这么多 vol_20 观测，否则视为样本不足（不参与状态识别与波动预警）
MIN_VOL_SAMPLES = 60
# 计算一次完整特征所需的最少价格点：20 日波动窗口 + 至少 1 个观测
MIN_PRICE_POINTS = VOL_WINDOW + 1


def daily_returns(values: Sequence[float]) -> list[float]:
    """日收益率序列；上一期价格为 0（异常数据）时跳过该点。"""
    returns: list[float] = []
    for index in range(1, len(values)):
        previous = values[index - 1]
        if previous:
            returns.append(values[index] / previous - 1.0)
    return returns


def pct_change(values: Sequence[float], periods: int) -> float | None:
    if periods <= 0 or len(values) <= periods:
        return None
    base = values[-periods - 1]
    if not base:
        return None
    return values[-1] / base - 1.0


def stdev(values: Sequence[float]) -> float | None:
    count = len(values)
    if count < 2:
        return None
    mean = math.fsum(values) / count
    variance = math.fsum((value - mean) ** 2 for value in values) / (count - 1)
    return math.sqrt(variance) if variance > 0 else 0.0


def annualized_volatility(returns: Sequence[float], window: int = VOL_WINDOW) -> float | None:
    if len(returns) < window:
        return None
    deviation = stdev(returns[-window:])
    return None if deviation is None else deviation * math.sqrt(TRADING_DAYS_PER_YEAR)


def rolling_volatility(returns: Sequence[float], window: int = VOL_WINDOW) -> list[float]:
    """逐日滚动的年化波动率，长度 = len(returns) - window + 1（不足窗口返回空）。"""
    count = len(returns)
    if window < 2 or count < window:
        return []
    prefix = [0.0] * (count + 1)
    prefix_sq = [0.0] * (count + 1)
    for index, value in enumerate(returns):
        prefix[index + 1] = prefix[index] + value
        prefix_sq[index + 1] = prefix_sq[index] + value * value
    series: list[float] = []
    for end in range(window, count + 1):
        total = prefix[end] - prefix[end - window]
        total_sq = prefix_sq[end] - prefix_sq[end - window]
        mean = total / window
        variance = (total_sq - window * mean * mean) / (window - 1)
        series.append(math.sqrt(variance * TRADING_DAYS_PER_YEAR) if variance > 0 else 0.0)
    return series


def percentile_rank(samples: Sequence[float], value: float) -> float | None:
    """value 在 samples 中的分位（≤ value 的占比 × 100）。"""
    if not samples:
        return None
    hits = sum(1 for sample in samples if sample <= value)
    return hits / len(samples) * 100.0


def moving_average(values: Sequence[float], window: int = MA_WINDOW) -> float | None:
    if len(values) < window:
        return None
    return math.fsum(values[-window:]) / window


def drawdown(values: Sequence[float], window: int = DRAWDOWN_WINDOW) -> float | None:
    if len(values) < window:
        return None
    recent = values[-window:]
    peak = max(recent)
    if not peak:
        return None
    return values[-1] / peak - 1.0


def compute_asset_features(
    prices: Sequence[float],
    *,
    vol_window: int = VOL_WINDOW,
    vol_percentile_window: int = VOL_PERCENTILE_WINDOW,
    ma_window: int = MA_WINDOW,
    drawdown_window: int = DRAWDOWN_WINDOW,
) -> dict[str, float | int | None]:
    """计算单资产特征；数据不足的字段为 None。"""
    values = [float(value) for value in prices]
    returns = daily_returns(values)
    vol_series = rolling_volatility(returns, vol_window)
    current_vol = vol_series[-1] if vol_series else None
    vol_samples = vol_series[-vol_percentile_window:] if vol_series else []
    vol_percentile = (
        percentile_rank(vol_samples, current_vol)
        if current_vol is not None and len(vol_samples) >= MIN_VOL_SAMPLES
        else None
    )
    average = moving_average(values, ma_window)
    features: dict[str, float | int | None] = {
        "ret_1d": pct_change(values, 1),
        "ret_5d": pct_change(values, 5),
        "ret_20d": pct_change(values, 20),
        "vol_20": current_vol,
        "vol_pct_120": vol_percentile,
        "vol_samples": len(vol_samples),
        "ma_gap_20": (values[-1] / average - 1.0) if average else None,
        "drawdown_60": drawdown(values, drawdown_window),
    }
    return {key: (round(value, 6) if isinstance(value, float) else value) for key, value in features.items()}


def market_breadth(prices_by_asset: dict[str, Sequence[float]]) -> float | None:
    """20 日上涨资产占比（0-1）。"""
    up = 0
    total = 0
    for prices in prices_by_asset.values():
        change = pct_change(prices, 20)
        if change is None:
            continue
        total += 1
        if change > 0:
            up += 1
    return round(up / total, 4) if total else None
