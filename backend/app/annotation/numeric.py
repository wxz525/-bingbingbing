"""宏观指标数值解析与数值比较（仅供规则内部推导，不作为标注字段）。

解决四类真实数据问题：
1. 单位/百分号：``3.5%``、``3.5％``、``50.3``、``1.2万亿``；
2. 区间值：``1.2-1.5``、``-0.3~0.1``（不可比较，返回 None）；
3. 修订值/注释：``3.5(前值修正)``、``3.5（预估）``、``未公布``；
4. 精度误差：``3.4999999`` 与 ``3.5`` 应视为相等。

同时提供指标极性判断：``失业率上升`` 不是改善，极性为 -1。
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

_NUM = r"[-+]?\d+(?:\.\d+)?"
_RANGE_RE = re.compile(rf"^\s*({_NUM})\s*[-~至到]\s*({_NUM})\s*%?\s*$")
_PERCENT_RE = re.compile(r"%|％")
_REVISION_TOKENS = ("修正", "修订", "revised", "revise")
_MISSING_TOKENS = ("未公布", "未披露", "n/a", "na", "—", "-", "--", "暂无")
_UNIT_RE = re.compile(r"(万亿|亿|万|千|百|百分点|个基点|bp|bps|%|％)")
# 数量级单位换算：让“1.2万亿”与“12000亿”可以比较；百分比/基点不做数量级缩放
UNIT_SCALE = {"万亿": 1e12, "亿": 1e8, "万": 1e4, "千": 1e3, "百": 1e2}

# 反向指标：数值越高越“差”，用于把“高于预期”翻译成宏观含义
REVERSE_INDICATORS = (
    "失业率", "失业人数", "初请", "续请", "领取失业金", "jobless", "unemployment",
    "破产", "违约", "通胀预期上行风险",
)


def parse_metric(raw: Any) -> dict[str, Any]:
    """解析单个指标原始值。

    返回 ``{"value": float|None, "kind": ..., "percent": bool, "unit": str|None,
    "scale": float, "normalized": float|None, "revised": bool, "raw": str|None}``。

    ``kind`` 取值：numeric / range / missing / empty / malformed。
    ``normalized`` 已按数量级单位（万亿/亿/万/千）换算，用于跨单位比较。
    """
    empty = {
        "value": None, "kind": "empty", "percent": False, "unit": None,
        "scale": 1.0, "normalized": None, "revised": False, "raw": None,
    }
    if raw is None:
        return empty
    text = str(raw).strip()
    if text == "":
        return empty
    lowered = text.lower()
    if lowered in _MISSING_TOKENS:
        return {**empty, "kind": "missing", "raw": text}

    revised = any(token in lowered for token in _REVISION_TOKENS)
    percent = bool(_PERCENT_RE.search(text))
    unit_match = _UNIT_RE.search(text)
    unit = unit_match.group(1) if unit_match else None
    scale = UNIT_SCALE.get(unit or "", 1.0)

    if _RANGE_RE.match(text):
        return {
            "value": None, "kind": "range", "percent": percent, "unit": unit,
            "scale": scale, "normalized": None, "revised": revised, "raw": text,
        }

    # 去掉括号注释后再取数字（如 "3.5(前值修正)"）
    head = re.split(r"[（(]", text, maxsplit=1)[0]
    match = re.search(_NUM, head)
    if not match:
        return {
            "value": None, "kind": "malformed", "percent": percent, "unit": unit,
            "scale": scale, "normalized": None, "revised": revised, "raw": text,
        }
    try:
        value = float(match.group(0))
    except ValueError:
        return {
            "value": None, "kind": "malformed", "percent": percent, "unit": unit,
            "scale": scale, "normalized": None, "revised": revised, "raw": text,
        }
    return {
        "value": value, "kind": "numeric", "percent": percent, "unit": unit,
        "scale": scale, "normalized": value * scale, "revised": revised, "raw": text,
    }


def to_number(raw: Any) -> float | None:
    """把原始值转成可跨单位比较的 number，不可比较返回 None。"""
    parsed = parse_metric(raw)
    return parsed["normalized"] if parsed["kind"] == "numeric" else None


def resolve_values(event: dict[str, Any]) -> tuple[float | None, float | None]:
    """从事件字典解析 (实际值, 预测值)，优先数值列，其次原始文本列。"""
    fact = event.get("indicator_fact")
    if fact is None:
        fact = to_number(event.get("fact_raw"))
    forecast = event.get("indicator_forecast")
    if forecast is None:
        forecast = to_number(event.get("forecast_raw"))
    return (
        float(fact) if isinstance(fact, (int, float)) else to_number(fact),
        float(forecast) if isinstance(forecast, (int, float)) else to_number(forecast),
    )


def compare_values(
    fact: float | None,
    forecast: float | None,
    *,
    tolerance: float = 1e-6,
) -> str:
    """比较实际值与预测值，返回 above / in_line / below / no_forecast。

    ``tolerance`` 用于吸收浮点精度误差；两值都缺失或任一缺失时返回 no_forecast，
    不臆造“符合预期”。
    """
    if fact is None or forecast is None:
        return "no_forecast"
    diff = fact - forecast
    scale = max(abs(fact), abs(forecast), 1.0)
    if abs(diff) <= max(tolerance, scale * 1e-9):
        return "in_line"
    return "above" if diff > 0 else "below"


def indicator_polarity(indicator_name: str) -> int:
    """指标极性：+1 表示“数值越高越好/越热”，-1 表示反向指标。"""
    name = (indicator_name or "").lower()
    for pattern in REVERSE_INDICATORS:
        if pattern.lower() in name:
            return -1
    return 1


def is_revision(event: dict[str, Any]) -> bool:
    """判断该事件是否为前值修订（原始文本含“修正/修订”）。"""
    for key in ("former_raw", "fact_raw", "forecast_raw", "indicator_name"):
        if any(token in str(event.get(key) or "") for token in _REVISION_TOKENS):
            return True
    return False


_TS_PATTERNS = (
    re.compile(r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?$"),
    re.compile(r"^(\d{4})-(\d{2})-(\d{2})$"),
)


def normalize_timestamp(value: Any) -> str | None:
    """把时间统一为 ``YYYY-MM-DDTHH:MM:SS``；无法确定时返回 None。

    不猜测、不补默认值：非法或缺失一律返回 None，由调用方显式排除并报告。
    带时区后缀的 ISO 串（如 ``2026-12-15T02:56:54+00:00`` / ``Z`` 结尾）属于
    精确时间，统一换算为 UTC 后去掉后缀，避免存量数据在复核时被自己卡住。
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    for pattern in _TS_PATTERNS:
        match = pattern.match(text)
        if not match:
            continue
        parts = [int(g) if g is not None else 0 for g in match.groups()]
        year, month, day = parts[0], parts[1], parts[2]
        hour = parts[3] if len(parts) > 3 else 0
        minute = parts[4] if len(parts) > 4 else 0
        second = parts[5] if len(parts) > 5 else 0
        if not (1 <= month <= 12 and hour <= 23 and minute <= 59 and second <= 59):
            return None
        try:
            datetime(year, month, day, hour, minute, second)
        except ValueError:
            # 2024-02-30 这类不存在的日期必须判为非法，不能静默接受
            return None
        return f"{year:04d}-{month:02d}-{day:02d}T{hour:02d}:{minute:02d}:{second:02d}"
    # 兼容带时区后缀的 ISO 8601 串：换算成 UTC 后去掉时区
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed.isoformat(timespec="seconds")
