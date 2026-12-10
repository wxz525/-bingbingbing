"""预警规则：价格异动、波动率抬升、深度回撤与市场状态切换。

冷却规则：同一「对象 + 规则」在 5 个交易日内只触发一次（按 bar 序号计算，
不是墙钟时间），因此回放历史时同一根 bar 重复处理不会重复入库
（存储层另有 (scope, rule, trade_date) 唯一约束兜底）。
"""
from __future__ import annotations

from collections.abc import Mapping, MutableMapping

ALERT_COOLDOWN_BARS = 5

PRICE_MOVE_WARNING = 0.03
PRICE_MOVE_HIGH = 0.05
VOL_SPIKE_WARNING = 90.0
VOL_SPIKE_HIGH = 97.0
DRAWDOWN_WARNING = -0.10
DRAWDOWN_HIGH = -0.20
MIN_VOL_SAMPLES_FOR_ALERT = 60

RULE_LABELS = {
    "PRICE_MOVE": "价格异动",
    "VOL_SPIKE": "波动率抬升",
    "DRAWDOWN": "深度回撤",
    "STATE_SHIFT": "状态切换",
}

MARKET_SCOPE = "MARKET"


def _cooldown_ok(
    scope: str,
    rule: str,
    bar_index: int,
    last_fired: MutableMapping[str, int],
) -> bool:
    key = f"{scope}|{rule}"
    last = last_fired.get(key)
    if last is not None and bar_index - last < ALERT_COOLDOWN_BARS:
        return False
    last_fired[key] = bar_index
    return True


def _alert(
    *,
    rule: str,
    level: str,
    scope: str,
    trade_date: str,
    value: float,
    threshold: float,
    message: str,
) -> dict[str, object]:
    return {
        "rule": rule,
        "rule_label": RULE_LABELS.get(rule, rule),
        "level": level,
        "scope": scope,
        "trade_date": trade_date,
        "value": round(float(value), 6),
        "threshold": round(float(threshold), 6),
        "message": message,
    }


def evaluate_asset_alerts(
    asset: str,
    features: Mapping[str, object],
    trade_date: str,
    bar_index: int,
    last_fired: MutableMapping[str, int],
) -> list[dict[str, object]]:
    """单资产三类规则；按 bar 序号做冷却。"""
    alerts: list[dict[str, object]] = []
    ret_1d = _as_float(features.get("ret_1d"))
    if ret_1d is not None:
        magnitude = abs(ret_1d)
        level = None
        threshold = 0.0
        if magnitude >= PRICE_MOVE_HIGH:
            level, threshold = "high", PRICE_MOVE_HIGH
        elif magnitude >= PRICE_MOVE_WARNING:
            level, threshold = "warning", PRICE_MOVE_WARNING
        if level and _cooldown_ok(asset, "PRICE_MOVE", bar_index, last_fired):
            direction = "上涨" if ret_1d > 0 else "下跌"
            alerts.append(
                _alert(
                    rule="PRICE_MOVE",
                    level=level,
                    scope=asset,
                    trade_date=trade_date,
                    value=ret_1d,
                    threshold=threshold,
                    message=f"{asset} 单日{direction} {abs(ret_1d):.2%}，超过 {threshold:.0%} 阈值",
                )
            )

    vol_pct = _as_float(features.get("vol_pct_120"))
    vol = _as_float(features.get("vol_20"))
    samples = features.get("vol_samples")
    if (
        vol_pct is not None
        and vol is not None
        and isinstance(samples, int)
        and samples >= MIN_VOL_SAMPLES_FOR_ALERT
    ):
        level = None
        if vol_pct >= VOL_SPIKE_HIGH:
            level = "high"
        elif vol_pct >= VOL_SPIKE_WARNING:
            level = "warning"
        if level and _cooldown_ok(asset, "VOL_SPIKE", bar_index, last_fired):
            alerts.append(
                _alert(
                    rule="VOL_SPIKE",
                    level=level,
                    scope=asset,
                    trade_date=trade_date,
                    value=vol_pct,
                    threshold=VOL_SPIKE_HIGH if level == "high" else VOL_SPIKE_WARNING,
                    message=(
                        f"{asset} 20 日年化波动率 {vol:.2%}，"
                        f"处于近 120 个波动观测的 {vol_pct:.0f}% 分位"
                    ),
                )
            )

    drawdown = _as_float(features.get("drawdown_60"))
    if drawdown is not None:
        level = None
        threshold = 0.0
        if drawdown <= DRAWDOWN_HIGH:
            level, threshold = "high", DRAWDOWN_HIGH
        elif drawdown <= DRAWDOWN_WARNING:
            level, threshold = "warning", DRAWDOWN_WARNING
        if level and _cooldown_ok(asset, "DRAWDOWN", bar_index, last_fired):
            alerts.append(
                _alert(
                    rule="DRAWDOWN",
                    level=level,
                    scope=asset,
                    trade_date=trade_date,
                    value=drawdown,
                    threshold=threshold,
                    message=f"{asset} 较近 60 日高点回撤 {abs(drawdown):.2%}，达到 {abs(threshold):.0%} 阈值",
                )
            )
    return alerts


def evaluate_state_shift(
    previous_label: str | None,
    current_label: str,
    trade_date: str,
    bar_index: int,
    last_fired: MutableMapping[str, int],
) -> dict[str, object] | None:
    """市场状态切换预警；切入「下行 · 高波动」视为 high。"""
    from app.pipeline.regime import LABEL_DESCRIPTIONS

    if previous_label is None or previous_label == current_label:
        return None
    # mixed 表示核心资产没有一致状态，属于「无状态」，切换进/出 mixed 不作为状态切换预警
    if previous_label == "mixed" or current_label == "mixed":
        return None
    if not _cooldown_ok(MARKET_SCOPE, "STATE_SHIFT", bar_index, last_fired):
        return None
    level = "high" if current_label == "bear_high_vol" else "warning"
    previous_text = LABEL_DESCRIPTIONS.get(previous_label, previous_label)
    current_text = LABEL_DESCRIPTIONS.get(current_label, current_label)
    return _alert(
        rule="STATE_SHIFT",
        level=level,
        scope=MARKET_SCOPE,
        trade_date=trade_date,
        value=float(bar_index),
        threshold=0.0,
        message=f"市场状态由「{previous_text}」切换为「{current_text}」",
    )


def _as_float(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None
