"""市场状态识别：把特征字典映射为「趋势 × 波动」状态标签。

单资产标签：{trend}_{vol_bucket}_vol
- trend：ret_20d ≥ +3% → bull；≤ -3% → bear；其余 range
- vol_bucket：vol_pct_120 ≥ 80 → high；≤ 40 → low；其余 mid

市场标签：核心资产（默认 6 个 A 股/港股/美股指数）对「趋势」投票、对「波动档位」取中位数：
- 趋势最高票占比 ≥ 60%（6 个资产即 4/6）才认定为该趋势，否则为 mixed；
- 波动档位按「低 < 中 < 高」排序取中位数，避免少量极端资产把标签打成 mixed；
- 趋势为 mixed 时联合标签记为 mixed，置信度 = 趋势最高票占比。
"""
from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Mapping

TREND_BULL_THRESHOLD = 0.03
TREND_BEAR_THRESHOLD = -0.03
VOL_HIGH_PERCENTILE = 80.0
VOL_LOW_PERCENTILE = 40.0
MARKET_CONSENSUS_RATIO = 0.6

TREND_LABELS = {"bull": "上行", "range": "震荡", "bear": "下行", "mixed": "分化"}
VOL_LABELS = {"high": "高波动", "mid": "中波动", "low": "低波动", "mixed": "分化"}

LABEL_DESCRIPTIONS: dict[str, str] = {
    "bull_low_vol": "上行 · 低波动（趋势健康）",
    "bull_mid_vol": "上行 · 中波动",
    "bull_high_vol": "上行 · 高波动（追高风险）",
    "range_low_vol": "震荡 · 低波动（观望）",
    "range_mid_vol": "震荡 · 中波动",
    "range_high_vol": "震荡 · 高波动（分歧加剧）",
    "bear_low_vol": "下行 · 低波动（阴跌）",
    "bear_mid_vol": "下行 · 中波动",
    "bear_high_vol": "下行 · 高波动（风险释放）",
    "mixed": "分化（无一致状态）",
}


def classify_trend(ret_20d: float | None) -> str | None:
    if ret_20d is None:
        return None
    if ret_20d >= TREND_BULL_THRESHOLD:
        return "bull"
    if ret_20d <= TREND_BEAR_THRESHOLD:
        return "bear"
    return "range"


def classify_volatility(vol_pct_120: float | None) -> str | None:
    if vol_pct_120 is None:
        return None
    if vol_pct_120 >= VOL_HIGH_PERCENTILE:
        return "high"
    if vol_pct_120 <= VOL_LOW_PERCENTILE:
        return "low"
    return "mid"


def asset_state(features: Mapping[str, object]) -> dict[str, object] | None:
    """单资产状态；ret_20d 或 vol_pct_120 缺失（历史不足）时返回 None。"""
    trend = classify_trend(_as_float(features.get("ret_20d")))
    vol_bucket = classify_volatility(_as_float(features.get("vol_pct_120")))
    if trend is None or vol_bucket is None:
        return None
    label = f"{trend}_{vol_bucket}_vol"
    return {
        "trend": trend,
        "vol_bucket": vol_bucket,
        "label": label,
        "label_text": LABEL_DESCRIPTIONS.get(label, label),
    }


VOL_ORDER = {"low": 0, "mid": 1, "high": 2}
VOL_BY_ORDER = {0: "low", 1: "mid", 2: "high"}


def _median_vol_bucket(buckets: list[str]) -> str | None:
    """波动档位取中位数（低 < 中 < 高）；偶数个取上中位数。"""
    if not buckets:
        return None
    ordered = sorted(VOL_ORDER[bucket] for bucket in buckets if bucket in VOL_ORDER)
    if not ordered:
        return None
    return VOL_BY_ORDER[ordered[len(ordered) // 2]]


def aggregate_market(
    asset_states: Mapping[str, Mapping[str, object]],
    core_assets: Iterable[str],
    *,
    breadth_20: float | None = None,
) -> dict[str, object]:
    """核心资产趋势投票 + 波动档位中位数；趋势不足共识门槛即为 mixed。"""
    core = [name for name in core_assets if name in asset_states]
    trend_votes = Counter(str(asset_states[name]["trend"]) for name in core)
    vol_votes = Counter(str(asset_states[name]["vol_bucket"]) for name in core)
    result: dict[str, object] = {
        "label": "mixed",
        "label_text": LABEL_DESCRIPTIONS["mixed"],
        "trend": "mixed",
        "vol_bucket": "mixed",
        "confidence": 0.0,
        "consensus": 0,
        "required": 0,
        "core_count": len(core),
        "votes": {"trend": dict(trend_votes), "vol": dict(vol_votes)},
        "breadth_20": breadth_20,
    }
    if not core:
        return result
    required = max(1, math.ceil(len(core) * MARKET_CONSENSUS_RATIO))
    trend, trend_count = trend_votes.most_common(1)[0]
    result.update(required=required, consensus=trend_count, confidence=round(trend_count / len(core), 4))
    vol_bucket = _median_vol_bucket([str(asset_states[name]["vol_bucket"]) for name in core])
    if trend_count < required or vol_bucket is None:
        return result
    label = f"{trend}_{vol_bucket}_vol"
    result.update(
        label=label,
        label_text=LABEL_DESCRIPTIONS.get(label, label),
        trend=trend,
        vol_bucket=vol_bucket,
    )
    return result


def _as_float(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None
