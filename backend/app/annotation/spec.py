"""宏观事件标注规范：枚举、量表与状态机的唯一真源。

前后端不得在多处重复定义枚举值；本文件是服务端的唯一来源，前端通过
``/api/v1/macro-annotation/spec`` 读取选项。

设计原则：
- 不判断“高于/低于市场预期”：预期不可知，标注只做可观察事实与影响研判。
- 事件的利好/利空针对“相关公司或相关行业”，与各资产类别方向分开标注；
  宏观含义（增长/通胀/宽松/紧缩/风险）仍需单独给出。
- “降息”“增长”“利好”等关键词不能直接决定标签，否定 / 转折 / 多空
  并存 / 信息不足时允许标为中性或不确定。
- 评分与置信度都允许留空，避免强行输出无依据的数字。
"""
from __future__ import annotations

from enum import Enum
from typing import Any


# ---------------------------------------------------------------------------
# 事件类型
# ---------------------------------------------------------------------------
class EventType(str, Enum):
    """宏观事件类型。"""

    ECONOMIC_DATA = "economic_data"       # 经济数据（CPI、PMI、就业、GDP 等）
    CENTRAL_BANK = "central_bank"          # 央行政策（利率决议、QE、缩表等）
    FISCAL = "fiscal"                      # 财政政策（预算、税收、补贴等）
    REGULATORY = "regulatory"              # 监管政策
    GEOPOLITICAL = "geopolitical"          # 地缘事件
    OTHER = "other"


# ---------------------------------------------------------------------------
# 对相关公司/行业的利好利空判断
# ---------------------------------------------------------------------------
class Sentiment(str, Enum):
    """事件对相关公司或相关行业的利好/利空判断（主观研判，不依赖市场预期）。

    只描述“对该事件涉及的公司/行业是利好还是利空”，不等同于各资产类别方向。
    无明确指向、多空并存或信息不足时选 ``uncertain``，不强行下结论。
    """

    POSITIVE = "positive"    # 利好
    NEGATIVE = "negative"    # 利空
    NEUTRAL = "neutral"      # 中性
    UNCERTAIN = "uncertain"  # 不确定（多空并存 / 信息不足）


# ---------------------------------------------------------------------------
# 宏观含义（多选）
# ---------------------------------------------------------------------------
class MacroMeaning(str, Enum):
    """事件的宏观经济含义，允许同时选择多个。"""

    GROWTH_UP = "growth_up"           # 偏增长（上行）
    GROWTH_DOWN = "growth_down"       # 增长承压
    INFLATION_UP = "inflation_up"     # 偏通胀
    INFLATION_DOWN = "inflation_down"  # 通胀回落
    EASING = "easing"                 # 偏宽松（货币/流动性投放）
    TIGHTENING = "tightening"         # 偏紧缩（货币/流动性回收）
    LIQUIDITY_UP = "liquidity_up"     # 流动性改善
    LIQUIDITY_DOWN = "liquidity_down"  # 流动性收紧/紧张
    CREDIT_STRESS = "credit_stress"   # 信用/金融稳定压力上升
    POLICY_UNCERTAINTY = "policy_uncertainty"  # 政策不确定性上升
    RISK_APPETITE_UP = "risk_appetite_up"      # 风险偏好上升
    RISK_APPETITE_DOWN = "risk_appetite_down"  # 风险偏好下降
    RISK_UP = "risk_up"               # 风险上升（保留旧值）
    UNCLEAR = "unclear"               # 影响不明确


# ---------------------------------------------------------------------------
# 影响对象（资产类别）
# ---------------------------------------------------------------------------
class AssetClass(str, Enum):
    """受影响的资产类别。同一事件对不同资产方向可以不同。"""

    EQUITY = "equity"      # 股票
    BOND = "bond"          # 债券
    FX = "fx"              # 汇率
    COMMODITY = "commodity"  # 商品


# ---------------------------------------------------------------------------
# 方向
# ---------------------------------------------------------------------------
class Direction(str, Enum):
    """对某资产类别的影响方向。"""

    POSITIVE = "positive"    # 偏正面
    NEGATIVE = "negative"    # 偏负面
    NEUTRAL = "neutral"      # 中性
    MIXED = "mixed"          # 混合（多空并存）
    UNCERTAIN = "uncertain"  # 不确定


# ---------------------------------------------------------------------------
# 评分量表（-2 ~ +2）
# ---------------------------------------------------------------------------
SCORE_MIN = -2
SCORE_MAX = 2

SCORE_MEANING: dict[int, str] = {
    -2: "显著负面（强确定性利空该资产）",
    -1: "偏负面（倾向利空）",
    0: "中性或影响微弱",
    1: "偏正面（倾向利好）",
    2: "显著正面（强确定性利好该资产）",
}


# ---------------------------------------------------------------------------
# 置信度
# ---------------------------------------------------------------------------
class Confidence(str, Enum):
    """置信度等级及判断标准。"""

    LOW = "low"          # 低：缺少预期值或传导逻辑不清晰，仅作弱判断
    MEDIUM = "medium"    # 中：有明确数据与一般传导逻辑，但幅度或方向存在分歧
    HIGH = "high"        # 高：数据与传导逻辑清晰、指向明确且历史表现一致


CONFIDENCE_LEVEL = {Confidence.LOW: 1, Confidence.MEDIUM: 2, Confidence.HIGH: 3}


# ---------------------------------------------------------------------------
# 影响期限 / 有效期
# ---------------------------------------------------------------------------
class Horizon(str, Enum):
    """事件标签对应的投研时间窗口口径。

    - ``short``：短期，公布后 1 个交易日 ~ 2 周内主导资产价格反应；
    - ``medium``：中期，1 ~ 3 个月（一个季度内）的宏观叙事与仓位调整；
    - ``long``：长期，3 个月以上，改变中期趋势或政策路径的判断。

    标注者按“该判断在哪个窗口内成立”选择；一个事件只选一个主窗口，
    若短中长期都有影响，选择影响最确定的那一个并在理由中补充说明。
    """

    SHORT = "short"
    MEDIUM = "medium"
    LONG = "long"


# ---------------------------------------------------------------------------
# 事件重要性 / 影响级别
# ---------------------------------------------------------------------------
class Importance(str, Enum):
    """事件对市场的影响级别（标注规则见 CONFIDENCE/HORIZON 之外的单列定义）。

    - ``low``：常规数据或影响局限于单一资产、幅度低于历史中位数；
    - ``medium``：主流关注数据（如核心 CPI、PMI、常规利率决议），影响多个资产；
    - ``high``：系统重要性事件（大型经济体利率决议、超预期通胀/就业、突发地缘冲突），
      可能改变宏观主线或触发跨资产同步调整。

    规则：按“是否改变宏观主线”优先，其次按“是否跨资产共振”，
    禁止使用单一综合打分替代该字段。
    """

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


# 枚举中文标签（服务端唯一定义，前端通过 /spec 获取）
LABELS: dict[str, dict[str, str]] = {
    "event_type": {
        "economic_data": "经济数据",
        "central_bank": "央行政策",
        "fiscal": "财政政策",
        "regulatory": "监管政策",
        "geopolitical": "地缘事件",
        "other": "其他",
    },
    "sentiment": {
        "positive": "利好",
        "negative": "利空",
        "neutral": "中性",
        "uncertain": "不确定",
    },
    "macro_meaning": {
        "growth_up": "偏增长",
        "growth_down": "增长承压",
        "inflation_up": "偏通胀",
        "inflation_down": "通胀回落",
        "easing": "偏宽松",
        "tightening": "偏紧缩",
        "liquidity_up": "流动性改善",
        "liquidity_down": "流动性收紧",
        "credit_stress": "信用/金融稳定压力",
        "policy_uncertainty": "政策不确定性",
        "risk_appetite_up": "风险偏好上升",
        "risk_appetite_down": "风险偏好下降",
        "risk_up": "风险上升",
        "unclear": "影响不明确",
    },
    "asset_class": {
        "equity": "股票",
        "bond": "债券",
        "fx": "汇率",
        "commodity": "商品",
    },
    "direction": {
        "positive": "偏正面",
        "negative": "偏负面",
        "neutral": "中性",
        "mixed": "混合",
        "uncertain": "不确定",
    },
    "confidence": {"low": "低", "medium": "中", "high": "高"},
    "status": {
        "draft": "待标注",
        "submitted": "待复核",
        "confirmed": "已确认",
        "rejected": "已驳回",
    },
    "horizon": {"short": "短期(1日-2周)", "medium": "中期(1-3月)", "long": "长期(3月以上)"},
    "importance": {"low": "低", "medium": "中", "high": "高"},
}


# ---------------------------------------------------------------------------
# 标注状态机
# ---------------------------------------------------------------------------
class AnnotationStatus(str, Enum):
    DRAFT = "draft"            # 待标注 / 草稿
    SUBMITTED = "submitted"    # 已标注，待复核
    CONFIRMED = "confirmed"    # 已确认（可进入训练集）
    REJECTED = "rejected"      # 已驳回


# 允许的状态流转：(当前状态, 动作) -> 目标状态
ALLOWED_TRANSITIONS: dict[tuple[AnnotationStatus, str], AnnotationStatus] = {
    (AnnotationStatus.DRAFT, "save"): AnnotationStatus.DRAFT,
    (AnnotationStatus.DRAFT, "submit"): AnnotationStatus.SUBMITTED,
    (AnnotationStatus.SUBMITTED, "revise"): AnnotationStatus.DRAFT,      # 复核者退回修改
    (AnnotationStatus.SUBMITTED, "confirm"): AnnotationStatus.CONFIRMED,
    (AnnotationStatus.SUBMITTED, "reject"): AnnotationStatus.REJECTED,
    # 双人标注分歧时，复核者按仲裁结论确认（仍进入 confirmed，但保留双方标签与仲裁意见）
    (AnnotationStatus.SUBMITTED, "arbitrate"): AnnotationStatus.CONFIRMED,
    (AnnotationStatus.CONFIRMED, "arbitrate"): AnnotationStatus.CONFIRMED,  # 已确认后仲裁改判，产生新版本
    (AnnotationStatus.CONFIRMED, "revise"): AnnotationStatus.DRAFT,      # 已确认后重新修改需走草稿再复核
    (AnnotationStatus.REJECTED, "revise"): AnnotationStatus.DRAFT,
    (AnnotationStatus.REJECTED, "submit"): AnnotationStatus.SUBMITTED,
}

# 复核者可执行的动作（需要 reviewer 权限）
REVIEW_ACTIONS = ("confirm", "reject", "revise", "arbitrate")
# 标注者可执行的动作（需要 annotator 权限）
ANNOTATE_ACTIONS = ("save", "submit")

# 已确认标签才允许进入训练集
TRAINABLE_STATUSES = frozenset({AnnotationStatus.CONFIRMED})

# 标注者角色
ANNOTATOR_ROLES = ("analyst", "admin")
REVIEWER_ROLES = ("admin",)

# 规范版本：新增字段/枚举口径变更时必须递增，并同步文档与 Pydantic 校验
SPEC_VERSION = "macro-annotation-v3"

# 已在规范中声明但允许留空的字段（缺失不是错误）
OPTIONAL_LABEL_FIELDS = ("horizon", "importance", "confidence", "rationale")


# ---------------------------------------------------------------------------
# 模型相关
# ---------------------------------------------------------------------------
class PredictionSource(str, Enum):
    """模型建议的来源。"""

    RULE = "rule"      # 关键词 / 规则基线
    LLM = "llm"        # 大模型辅助
    MODEL = "model"    # 训练出的轻量模型


# 可训练的标签维度（多标签：宏观含义 + 各资产方向）
TRAINABLE_FIELDS = ("macro_meaning", "asset_direction")

# ---------------------------------------------------------------------------
# 多任务训练目标定义
# ---------------------------------------------------------------------------
# kind: single = 单标签分类；multi = 多标签（每个标签一个 one-vs-rest 判别器）
# baseline: majority = 训练集多数类；rule = 规则/数值基线
MODEL_TARGETS: tuple[dict[str, Any], ...] = (
    {"name": "event_type", "kind": "single", "baseline": "rule", "label": "事件类型"},
    {"name": "sentiment", "kind": "single", "baseline": "majority", "label": "利好利空"},
    {"name": "macro_meaning", "kind": "multi", "baseline": "majority", "label": "宏观含义"},
    {"name": "direction:equity", "kind": "single", "baseline": "rule", "label": "股票方向"},
    {"name": "direction:bond", "kind": "single", "baseline": "rule", "label": "债券方向"},
    {"name": "direction:fx", "kind": "single", "baseline": "rule", "label": "汇率方向"},
    {"name": "direction:commodity", "kind": "single", "baseline": "rule", "label": "商品方向"},
    {"name": "intensity", "kind": "single", "baseline": "majority", "label": "影响强度"},
    {"name": "horizon", "kind": "single", "baseline": "majority", "label": "影响期限"},
    {"name": "importance", "kind": "single", "baseline": "majority", "label": "事件重要性"},
)

# 最小训练样本数：低于该值只允许继续用规则/大模型辅助，不宣称模型可靠
MIN_TRAIN_SAMPLES = 30
# 每个标签维度的最小类别样本数，低于则评估时给出小样本提示
MIN_PER_CLASS = 5
# 单个目标进入训练所需的最少样本数与最少类别数
MIN_TARGET_SAMPLES = 10
MIN_TARGET_CLASSES = 2


def is_valid_score(value: int | None) -> bool:
    return value is None or (SCORE_MIN <= value <= SCORE_MAX)


def allowed_next_statuses(current: AnnotationStatus) -> list[AnnotationStatus]:
    return sorted({target for (src, _), target in ALLOWED_TRANSITIONS.items() if src == current})
