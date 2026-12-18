"""宏观事件辅助标签建议（规则基线 + 可选大模型）。

**重要：** 本模块产出的只是“建议”，永远不能直接写入已确认的人工标签。
调用方必须显式写入 ``macro_model_prediction`` 表，并由人工复核后才能成为标准答案。

设计要点：
- 不把关键词当作结论：“降息”“增长”“利好”只作为线索，最终仍需给出
  宏观含义（增长/通胀/宽松/紧缩/风险）与各资产方向，允许混合或不确定。
- CPI 高于预测 ≠ 所有资产利空：先判断通胀含义，再分别推导股票/债券/汇率/商品。
- 数值与预测值仅用于内部传导推导，不输出“高于/低于预期”结论；
  对外建议的是“对相关公司/行业的利好利空”（sentiment）。
- 缺失预测值时按不确定处理，不强行给出方向评分。
- 否定 / 转折 / 多空并存时允许 ``mixed`` / ``uncertain``。
"""
from __future__ import annotations

import re
from typing import Any

from app.annotation.numeric import (
    compare_values,
    indicator_polarity,
    is_revision,
    parse_metric,
    resolve_values,
)
from app.annotation.spec import (
    AssetClass,
    Confidence,
    Direction,
    EventType,
    Horizon,
    Importance,
    MacroMeaning,
    PredictionSource,
    Sentiment,
)

# 指标关键词 -> 事件类型 + 资产传导方向模板
_INDICATOR_RULES: list[dict[str, Any]] = [
    {
        "names": ("cpi", "居民消费价格", "通胀"),
        "event_type": EventType.ECONOMIC_DATA,
        "above_meaning": [MacroMeaning.INFLATION_UP, MacroMeaning.TIGHTENING],
        "below_meaning": [MacroMeaning.INFLATION_DOWN, MacroMeaning.EASING],
        # 高于预期：通胀↑→紧缩预期↑→股债双杀，商品偏正面，汇率不确定
        "above_directions": {
            AssetClass.EQUITY: Direction.NEGATIVE,
            AssetClass.BOND: Direction.NEGATIVE,
            AssetClass.FX: Direction.UNCERTAIN,
            AssetClass.COMMODITY: Direction.POSITIVE,
        },
        "below_directions": {
            AssetClass.EQUITY: Direction.POSITIVE,
            AssetClass.BOND: Direction.POSITIVE,
            AssetClass.FX: Direction.UNCERTAIN,
            AssetClass.COMMODITY: Direction.NEGATIVE,
        },
    },
    {
        "names": ("pmi", "采购经理", "制造业景气"),
        "event_type": EventType.ECONOMIC_DATA,
        "above_meaning": [MacroMeaning.GROWTH_UP],
        "below_meaning": [MacroMeaning.GROWTH_DOWN],
        "above_directions": {
            AssetClass.EQUITY: Direction.POSITIVE,
            AssetClass.BOND: Direction.NEGATIVE,
            AssetClass.FX: Direction.POSITIVE,
            AssetClass.COMMODITY: Direction.POSITIVE,
        },
        "below_directions": {
            AssetClass.EQUITY: Direction.NEGATIVE,
            AssetClass.BOND: Direction.POSITIVE,
            AssetClass.FX: Direction.NEGATIVE,
            AssetClass.COMMODITY: Direction.NEGATIVE,
        },
    },
    {
        "names": ("gdp", "国内生产总值"),
        "event_type": EventType.ECONOMIC_DATA,
        "above_meaning": [MacroMeaning.GROWTH_UP],
        "below_meaning": [MacroMeaning.GROWTH_DOWN],
        "above_directions": {
            AssetClass.EQUITY: Direction.POSITIVE,
            AssetClass.BOND: Direction.NEGATIVE,
            AssetClass.FX: Direction.POSITIVE,
            AssetClass.COMMODITY: Direction.POSITIVE,
        },
        "below_directions": {
            AssetClass.EQUITY: Direction.NEGATIVE,
            AssetClass.BOND: Direction.POSITIVE,
            AssetClass.FX: Direction.NEGATIVE,
            AssetClass.COMMODITY: Direction.NEGATIVE,
        },
    },
    {
        "names": ("就业", "非农", "失业率", "新增就业"),
        "event_type": EventType.ECONOMIC_DATA,
        "above_meaning": [MacroMeaning.GROWTH_UP, MacroMeaning.TIGHTENING],
        "below_meaning": [MacroMeaning.GROWTH_DOWN, MacroMeaning.EASING],
        "above_directions": {
            AssetClass.EQUITY: Direction.MIXED,
            AssetClass.BOND: Direction.NEGATIVE,
            AssetClass.FX: Direction.POSITIVE,
            AssetClass.COMMODITY: Direction.NEUTRAL,
        },
        "below_directions": {
            AssetClass.EQUITY: Direction.MIXED,
            AssetClass.BOND: Direction.POSITIVE,
            AssetClass.FX: Direction.NEGATIVE,
            AssetClass.COMMODITY: Direction.NEUTRAL,
        },
    },
]

_POLICY_RULES: list[dict[str, Any]] = [
    {
        "names": ("降息", "降准", "qe", "量化宽松", "再贷款", "流动性投放"),
        "event_type": EventType.CENTRAL_BANK,
        "meaning": [MacroMeaning.EASING, MacroMeaning.GROWTH_UP],
        "directions": {
            AssetClass.EQUITY: Direction.POSITIVE,
            AssetClass.BOND: Direction.POSITIVE,
            AssetClass.FX: Direction.NEGATIVE,
            AssetClass.COMMODITY: Direction.POSITIVE,
        },
    },
    {
        "names": ("加息", "缩表", "taper", "收紧流动性"),
        "event_type": EventType.CENTRAL_BANK,
        "meaning": [MacroMeaning.TIGHTENING, MacroMeaning.GROWTH_DOWN],
        "directions": {
            AssetClass.EQUITY: Direction.NEGATIVE,
            AssetClass.BOND: Direction.NEGATIVE,
            AssetClass.FX: Direction.POSITIVE,
            AssetClass.COMMODITY: Direction.NEGATIVE,
        },
    },
]


def _match(text: str, rules: list[dict[str, Any]]) -> dict[str, Any] | None:
    lowered = (text or "").lower()
    for rule in rules:
        for name in rule["names"]:
            if name.lower() in lowered:
                return rule
    return None


def _compute_expectation_gap(fact: float | None, forecast: float | None) -> str:
    """内部使用：比较实际值与预测值（含浮点容差），仅用于推导宏观含义与方向。"""
    return compare_values(fact, forecast)


def _sentiment_from_direction(direction: Direction | None) -> Sentiment:
    """把“相关权益方向”折算成对相关公司/行业的利好利空建议。"""
    return {
        Direction.POSITIVE: Sentiment.POSITIVE,
        Direction.NEGATIVE: Sentiment.NEGATIVE,
        Direction.NEUTRAL: Sentiment.NEUTRAL,
    }.get(direction, Sentiment.UNCERTAIN)


def _suggest_importance(name: str, event_type: EventType) -> Importance:
    """事件重要性的规则提示（仅候选，人工可改）。"""
    lowered = (name or "").lower()
    if any(k in lowered for k in ("利率决议", "美联储", "加息", "降息", "非农", "cpi", "通胀", "gdp")):
        return Importance.HIGH
    if event_type in (EventType.CENTRAL_BANK, EventType.GEOPOLITICAL):
        return Importance.HIGH
    if any(k in lowered for k in ("pmi", "零售", "工业增加值", "就业", "社融", "m2", "财政")):
        return Importance.MEDIUM
    if event_type in (EventType.ECONOMIC_DATA, EventType.FISCAL, EventType.REGULATORY):
        return Importance.MEDIUM
    return Importance.LOW


def _suggest_horizon(name: str, event_type: EventType) -> Horizon:
    """影响期限的规则提示（仅候选，人工可改）。"""
    lowered = (name or "").lower()
    if event_type == EventType.GEOPOLITICAL or any(k in lowered for k in ("关税", "制裁", "冲突")):
        return Horizon.MEDIUM
    if event_type == EventType.FISCAL or any(k in lowered for k in ("预算", "税收", "长期")):
        return Horizon.LONG
    return Horizon.SHORT


def _score_from_direction(direction: Direction) -> int | None:
    return {
        Direction.POSITIVE: 1,
        Direction.NEGATIVE: -1,
        Direction.NEUTRAL: 0,
        Direction.MIXED: None,
        Direction.UNCERTAIN: None,
    }.get(direction)


def rule_suggest(event: dict[str, Any]) -> dict[str, Any]:
    """基于规则给出宏观事件标签建议。

    输入 ``event`` 需包含：indicator_name、indicator_fact / fact_raw、
    indicator_forecast / forecast_raw、indicator_former。返回建议字段与命中证据。
    本函数只产出候选，不写入人工标签。
    """
    name = str(event.get("indicator_name") or "")
    fact, forecast = resolve_values(event)
    gap = _compute_expectation_gap(fact, forecast)
    polarity = indicator_polarity(name)
    revision = is_revision(event)

    # 否定 / 转折 / 引用观点 / 多空并存 → 允许混合或不确定
    has_negation = any(token in name for token in ("不", "非", "未", "无", "低于", "不及"))
    has_turning = any(token in name for token in ("但", "然而", "不过", "虽然"))
    has_citation = any(token in name for token in ("称", "表示", "认为", "预计"))
    mixed_signal = has_turning or has_citation

    # 优先匹配政策类（利率决议等），再匹配经济数据
    policy_rule = _match(name, _POLICY_RULES)
    indicator_rule = _match(name, _INDICATOR_RULES)

    event_type = EventType.OTHER
    macro_meaning: list[MacroMeaning] = []
    directions: dict[AssetClass, Direction] = {}
    matched_names: list[str] = []

    if policy_rule:
        event_type = policy_rule["event_type"]
        macro_meaning = list(policy_rule["meaning"])
        directions = dict(policy_rule["directions"])
        matched_names = [n for n in policy_rule["names"] if n.lower() in name.lower()][:1]
        if has_negation:
            # “不降息”“暂不宽松”等否定表述与规则命中方向相反
            macro_meaning = [MacroMeaning.TIGHTENING, MacroMeaning.GROWTH_DOWN]
            directions = {asset: Direction.UNCERTAIN for asset in AssetClass}
    elif indicator_rule:
        event_type = indicator_rule["event_type"]
        matched_names = [n for n in indicator_rule["names"] if n.lower() in name.lower()][:1]
        # 反向指标（失业率等）：数值高于预测代表增长承压，需交换 above/below 语义
        effective = gap
        if polarity < 0 and gap in ("above", "below"):
            effective = "below" if gap == "above" else "above"
        if effective == "above":
            macro_meaning = list(indicator_rule["above_meaning"])
            directions = dict(indicator_rule["above_directions"])
        elif effective == "below":
            macro_meaning = list(indicator_rule["below_meaning"])
            directions = dict(indicator_rule["below_directions"])
        elif effective == "in_line":
            macro_meaning = []
            directions = {asset: Direction.NEUTRAL for asset in AssetClass}
        else:
            macro_meaning = [MacroMeaning.UNCLEAR]
            directions = {asset: Direction.UNCERTAIN for asset in AssetClass}
    else:
        # 未命中任何已知规则：事件类型按名称兜底，方向全部不确定
        if any(k in name for k in ("财政", "预算", "税收", "补贴")):
            event_type = EventType.FISCAL
        elif any(k in name for k in ("监管", "处罚", "合规", "牌照")):
            event_type = EventType.REGULATORY
        elif any(k in name for k in ("地缘", "冲突", "制裁", "战争")):
            event_type = EventType.GEOPOLITICAL
        macro_meaning = [MacroMeaning.UNCLEAR]
        directions = {asset: Direction.UNCERTAIN for asset in AssetClass}

    # 多空并存 / 转折 → 标为混合，不强行打分
    if mixed_signal:
        directions = {
            asset: (Direction.MIXED if d in (Direction.POSITIVE, Direction.NEGATIVE) else d)
            for asset, d in directions.items()
        }

    confidence = Confidence.HIGH if (indicator_rule and gap != "no_forecast") else Confidence.MEDIUM
    if mixed_signal or gap == "no_forecast" or revision:
        confidence = Confidence.LOW

    # 评分：仅对明确方向给 ±1，混合/不确定留空，避免强行打分
    asset_scores: dict[str, dict[str, Any]] = {}
    for asset, direction in directions.items():
        asset_scores[asset.value] = {
            "direction": direction.value,
            "score": _score_from_direction(direction),
        }

    horizon = _suggest_horizon(name, event_type)
    importance = _suggest_importance(name, event_type)

    rationale_parts = []
    if gap != "no_forecast" and fact is not None:
        rationale_parts.append(f"实际值 {fact}，市场预测 {forecast}")
    else:
        rationale_parts.append("未提供市场预测值")
    if macro_meaning:
        rationale_parts.append("宏观含义：" + "、".join(m.value for m in macro_meaning))
    if polarity < 0:
        rationale_parts.append("该指标为反向指标（数值上升不代表改善），已按极性换算")
    if revision:
        rationale_parts.append("检测到前值修订/注释，数据可比性下降")
    if mixed_signal:
        rationale_parts.append("文本含转折/引用，方向可能混合，建议人工复核")

    evidence = {
        "matched_rule": matched_names,
        "rule_bucket": "policy" if policy_rule else ("indicator" if indicator_rule else "fallback"),
        "inputs": {
            "indicator_name": name,
            "fact": fact,
            "fact_raw": event.get("fact_raw"),
            "forecast": forecast,
            "forecast_raw": event.get("forecast_raw"),
            "former": event.get("indicator_former"),
        },
        "numeric": {
            "fact_parse": parse_metric(event.get("fact_raw") or event.get("indicator_fact")),
            "forecast_parse": parse_metric(event.get("forecast_raw") or event.get("indicator_forecast")),
            "polarity": polarity,
            "revision": revision,
        },
        "flags": [
            flag for flag, hit in (
                ("negation", has_negation),
                ("turning", has_turning),
                ("citation", has_citation),
                ("revision", revision),
                ("no_forecast", gap == "no_forecast"),
            ) if hit
        ],
    }

    return {
        "event_type": event_type.value,
        "sentiment": _sentiment_from_direction(directions.get(AssetClass.EQUITY)).value,
        "macro_meaning": [m.value for m in macro_meaning],
        "asset_directions": asset_scores,
        "horizon": horizon.value,
        "importance": importance.value,
        "confidence": confidence.value,
        "rationale": "；".join(rationale_parts),
        "source": PredictionSource.RULE.value,
        "evidence": evidence,
    }


def llm_suggest(event: dict[str, Any], llm_tagger: Any | None = None) -> dict[str, Any] | None:
    """可选的大模型辅助建议。无可用 LLM 时返回 None，由规则兜底。"""
    if llm_tagger is None:
        return None
    try:
        text = f"{event.get('indicator_name')} 实际:{event.get('indicator_fact')} 预期:{event.get('indicator_forecast')} 前值:{event.get('indicator_former')}"
        result = llm_tagger.tag(text=text)
        if not result or not isinstance(result, dict):
            return None
        # 大模型输出只作为线索，仍需按规范字段结构化；这里只透传并标记来源
        return {
            "event_type": result.get("event_type"),
            "macro_meaning": result.get("macro_meaning", []),
            "asset_directions": result.get("asset_directions", {}),
            "horizon": result.get("horizon"),
            "importance": result.get("importance"),
            "confidence": result.get("confidence", Confidence.LOW.value),
            "rationale": result.get("rationale", ""),
            "source": PredictionSource.LLM.value,
            "evidence": {
                "llm_model": getattr(llm_tagger, "model_name", "unknown"),
                "prompt_version": getattr(llm_tagger, "prompt_version", "unknown"),
                "input_summary": text[:200],
            },
        }
    except Exception:
        return None


def extract_period(indicator_name: str) -> str | None:
    """从指标名称中提取数据所属时期，如“中国12月CPI数据”→“12月”。提取失败返回 None。"""
    match = re.search(r"(\d{4})年(\d{1,2})月", indicator_name or "")
    if match:
        return f"{match.group(1)}年{match.group(2)}月"
    match = re.search(r"(\d{1,2})月", indicator_name or "")
    if match:
        return f"{match.group(1)}月"
    match = re.search(r"(\d{4})年", indicator_name or "")
    if match:
        return f"{match.group(1)}年"
    return None
