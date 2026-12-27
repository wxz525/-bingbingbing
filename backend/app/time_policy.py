"""数据源时间口径策略（与 time_utils 配合使用）。

这里的每条规则都对应 docs/time-handling.md 中的说明，修改前请同步文档：

- 新闻：默认口径 A（公开信息历史研究，按可信发布时间 + 配置延迟）；可切换为口径 B
  （模拟现有采集系统，available_at 不早于历史采集时间）。
- 行情：按资产所属交易日历给出“收盘后可读”的时刻；无法确认收盘规则的序列退化为
  次日零点的保守规则，并标记 ``date_conservative``。
- 研报、公众号、指标、期货成交额等只有日期的数据：统一按次日零点保守推定。
- 任何“推定”都只写进 available_at，不写进 published_at，也不改原始日期。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.time_utils import (
    BASIS_DATE,
    BASIS_OBSERVED,
    BASIS_PUBLISHED,
    BASIS_SCHEDULE,
    BASIS_UNKNOWN,
    BEIJING,
    PRECISION_DATE,
    PRECISION_MINUTE,
    PRECISION_UNKNOWN,
    TimeParseError,
    date_only_available,
    get_zone,
    parse_time,
    precision_rank,
    to_utc,
)

UTC = timezone.utc

# --------------------------------------------------------------------------- #
# 新闻
# --------------------------------------------------------------------------- #
# 口径 A：public —— 按发布时间（+ 延迟）计算可用时间，用于“公开信息历史研究”。
# 口径 B：observed —— 还要求不早于历史首次采集时间，用于“模拟现有采集系统”。
NEWS_MODE_PUBLIC = "public"
NEWS_MODE_OBSERVED = "observed"


@dataclass(frozen=True)
class NewsTimePolicy:
    mode: str = NEWS_MODE_PUBLIC
    # 传播延迟：发布时间到“本系统可读”之间的保守缓冲，单位秒。
    delay_seconds: int = 0

    def describe(self) -> dict[str, object]:
        return {"mode": self.mode, "delay_seconds": self.delay_seconds}


DEFAULT_NEWS_POLICY = NewsTimePolicy()


@dataclass(frozen=True)
class NewsAvailability:
    available_at: datetime | None
    basis: str
    note: str = ""


def news_available_at(
    published: datetime | None,
    published_precision: str,
    collected: datetime | None = None,
    date_hint: date | None = None,
    policy: NewsTimePolicy = DEFAULT_NEWS_POLICY,
) -> NewsAvailability:
    """计算新闻的 ``available_at``。

    优先级：可信发布时间 → （口径 B）采集时间兜底 → 只有日期时的次日零点 → 未知。
    绝不把“本次导入数据库的时间”当成历史可用时间。
    """
    if published is not None and precision_rank(published_precision) >= precision_rank(PRECISION_MINUTE):
        available = published + timedelta(seconds=policy.delay_seconds)
        basis = BASIS_PUBLISHED
        note = "按发布时间"
        if policy.mode == NEWS_MODE_OBSERVED and collected is not None and collected > available:
            available = collected
            basis = BASIS_OBSERVED
            note = "按历史采集时间（不早于发布时间）"
        return NewsAvailability(available_at=available, basis=basis, note=note)

    if published is not None and published_precision == PRECISION_DATE:
        # 只有日期：当天结束前都算“不确定”，推迟到次日零点
        return NewsAvailability(
            available_at=date_only_available(published.astimezone(BEIJING).date(), BEIJING),
            basis=BASIS_DATE,
            note="仅有日期，按次日零点保守推定",
        )

    if date_hint is not None:
        return NewsAvailability(
            available_at=date_only_available(date_hint, BEIJING),
            basis=BASIS_DATE,
            note="仅有原始日期列，按次日零点保守推定",
        )

    if policy.mode == NEWS_MODE_OBSERVED and collected is not None:
        return NewsAvailability(
            available_at=collected,
            basis=BASIS_OBSERVED,
            note="仅有历史采集时间",
        )

    return NewsAvailability(available_at=None, basis=BASIS_UNKNOWN, note="无可靠时间")


# --------------------------------------------------------------------------- #
# 行情
# --------------------------------------------------------------------------- #
# 交易日历 → 收盘（或结算）时刻与所在时区。
# quality: exact=交易所有明确收盘时刻；estimated=按常规交易时段近似；unknown=无法确认。
_MARKET_CLOSE: dict[str, tuple[str, int, int, str, str]] = {
    # 交易日历标识: (IANA 时区, 小时, 分钟, 质量, 说明)
    "上交所交易日": ("Asia/Shanghai", 15, 0, "exact", "上交所 15:00 收盘"),
    "深交所交易日": ("Asia/Shanghai", 15, 0, "exact", "深交所 15:00 收盘"),
    "中证指数交易日": ("Asia/Shanghai", 15, 0, "exact", "中证指数按 A 股 15:00 收盘"),
    "TradingCalendar=HKEX": ("Asia/Hong_Kong", 16, 0, "exact", "港交所 16:00 收盘"),
    "TradingCalendar=NYSE": ("America/New_York", 16, 0, "exact", "纽交所 16:00 收盘"),
    "TradingCalendar=NASDAQ": ("America/New_York", 16, 0, "exact", "纳斯达克 16:00 收盘"),
    "TradingCalendar=TSE": ("Asia/Tokyo", 15, 0, "exact", "东交所 15:00 收盘"),
    "TradingCalendar=LSE": ("Europe/London", 16, 30, "exact", "伦交所 16:30 收盘"),
    "TradingCalendar=EUREX": ("Europe/Berlin", 17, 30, "estimated", "欧交所收盘时刻按常规时段近似"),
    "TradingCalendar=COMEX": ("America/New_York", 13, 30, "estimated", "COMEX 结算价按常规时段近似"),
    "TradingCalendar=NYMEX": ("America/New_York", 14, 30, "estimated", "NYMEX 结算价按常规时段近似"),
    "TradingCalendar=IPE": ("Europe/London", 19, 30, "estimated", "IPE 结算价按常规时段近似"),
    # 国内商品期货有夜盘，当日结算数据要到次日凌晨后才可靠
    "TradingCalendar=SHFE": ("Asia/Shanghai", 3, 0, "estimated", "上期所有夜盘，按次日 03:00 后可用"),
    "TradingCalendar=DCE": ("Asia/Shanghai", 3, 0, "estimated", "大商所有夜盘，按次日 03:00 后可用"),
    # 债券与自定义公布口径没有可靠时刻，走次日零点保守规则
    "中债公布日": ("Asia/Shanghai", 0, 0, "unknown", "中债估值公布时刻未确认"),
    "该序列实际公布日": ("Asia/Shanghai", 0, 0, "unknown", "实际公布时刻未确认"),
    "Days=Alldays": ("UTC", 0, 0, "unknown", "7×24 序列，供应商切分口径未确认"),
}


@dataclass(frozen=True)
class MarketAvailability:
    available_at: datetime | None
    basis: str
    quality: str
    note: str = ""
    timezone_name: str | None = None
    precision: str = PRECISION_DATE


def market_available_at(
    trade_date: date | str,
    trading_calendar: str | None,
) -> MarketAvailability:
    """交易日 → 该日收盘数据最早可被使用的时间。

    未配置的交易日历一律返回 ``available_at=None`` + ``quality='unknown'``，
    由调用方决定是排除还是仅展示，绝不假装盘中已知收盘价。
    """
    parsed = date.fromisoformat(trade_date) if isinstance(trade_date, str) else trade_date
    rule = _MARKET_CLOSE.get((trading_calendar or "").strip())
    if rule is None:
        return MarketAvailability(
            available_at=None,
            basis=BASIS_UNKNOWN,
            quality="unknown",
            note=f"未配置交易日历：{trading_calendar or '空'}",
            timezone_name=None,
        )
    zone_name, hour, minute, quality, note = rule
    if quality == "unknown":
        return MarketAvailability(
            available_at=date_only_available(parsed, get_zone(zone_name)),
            basis=BASIS_DATE,
            quality=quality,
            note=note,
            timezone_name=zone_name,
        )
    zone = get_zone(zone_name)
    if zone is None:  # pragma: no cover - 内置时区不会缺失
        return MarketAvailability(None, BASIS_UNKNOWN, "unknown", "时区数据缺失")
    target = parsed + timedelta(days=1) if hour < 9 else parsed
    moment = datetime(target.year, target.month, target.day, hour, minute)
    return MarketAvailability(
        available_at=to_utc(moment, zone),
        basis=BASIS_SCHEDULE,
        quality=quality,
        note=note,
        timezone_name=zone_name,
    )


# --------------------------------------------------------------------------- #
# 宏观经济日历
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class PlannedRelease:
    """宏观日历事件的时间口径。

    - ``planned_at``：原始 OccurDate/OccurTime 表示的计划公布时刻（不等于实际公布）。
    - ``actual_published_at``：可信的实际公布时间；原始数据没有该字段，恒为 None。
    - ``available_at``：允许进入严格历史分析的时刻。没有可信实际公布时间时为 None。
    - ``estimated_available_at``：基于计划时间的探索性估算（仅展示，严格模式禁用）。
    - ``forecast_available_at``：预测值可能在事件前已公开，保守按计划时间给出并标注推定。
    """

    planned_at: datetime | None
    actual_published_at: datetime | None
    available_at: datetime | None
    estimated_available_at: datetime | None
    forecast_available_at: datetime | None
    time_precision: str
    timezone_name: str | None
    quality: str
    note: str


def planned_release(
    occur_datetime: str | None,
    source_timezone: str | None,
    *,
    allow_estimated: bool = False,
) -> PlannedRelease:
    """把日历的 OccurDate/OccurTime 解释为计划公布时刻。

    “计划公布时间已到”不代表“实际值已经公开”，因此：
    - ``actual_published_at`` 恒为 None（原始数据没有实际公布时间）；
    - 严格口径 ``available_at`` 也为 None，实际值不进入严格历史分析；
    - 计划时间只用于两处探索性用途：单元格展示与 ``estimated_available_at``
      （``allow_estimated=True`` 时才给出，且 ``quality='estimated'``）。
    只有显式配置 ``CALENDAR_SOURCE_TIMEZONE`` 才能解释计划时刻，否则一律未知。
    """
    zone = get_zone(source_timezone)
    if not occur_datetime:
        return PlannedRelease(
            None, None, None, None, None, PRECISION_UNKNOWN, source_timezone, "unknown", "缺少事件时间"
        )
    if zone is None:
        return PlannedRelease(
            None,
            None,
            None,
            None,
            None,
            PRECISION_MINUTE,
            source_timezone or None,
            "unknown",
            "OccurTime 时区未确认（可配置 CALENDAR_SOURCE_TIMEZONE 后启用计划时刻解析）",
        )
    try:
        planned, precision = parse_time(occur_datetime, zone)
    except TimeParseError as exc:
        return PlannedRelease(
            None, None, None, None, None, PRECISION_MINUTE, source_timezone, "unknown",
            f"时间解析失败：{exc.reason}",
        )
    estimated = planned if allow_estimated else None
    return PlannedRelease(
        planned_at=planned,
        actual_published_at=None,
        available_at=None,
        estimated_available_at=estimated,
        forecast_available_at=planned,
        time_precision=precision,
        timezone_name=source_timezone,
        quality="estimated",
        note="仅有计划公布时间；实际公布时间未知，实际值在严格历史分析中排除",
    )


# --------------------------------------------------------------------------- #
# 其他数据源（只有日期的常规处理）
# --------------------------------------------------------------------------- #
def date_source_available(day: date | str, note: str = "") -> MarketAvailability:
    """研报 / 公众号 / 指标 / 成交额等“只有日期”的数据：次日零点保守可用。"""
    parsed = date.fromisoformat(day) if isinstance(day, str) else day
    return MarketAvailability(
        available_at=date_only_available(parsed, BEIJING),
        basis=BASIS_DATE,
        quality="estimated",
        note=note or "仅有日期，按次日零点保守推定",
        timezone_name="Asia/Shanghai",
    )


# --------------------------------------------------------------------------- #
# as_of 截止时间
# --------------------------------------------------------------------------- #
def parse_as_of(value: str | datetime | None) -> datetime | None:
    """解析历史分析截止时刻（严格模式）。

    - ``None``：表示没有传 as_of，返回 None，普通浏览接口维持原有行为。
    - 空字符串 / 非法日期 / 无法识别的时区：抛 ``TimeParseError``，
      由接口层转成 422，**绝不退化成“不过滤”**，避免未来信息泄露。
    - 纯日期 ``2024-05-10``：按北京时间当天 00:00 处理。
    - 带时间但不带时区：按北京时间解释（本系统决策时区），不依赖运行机器时区。
    - 带 Z / 偏移：按给定偏移解释。
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return to_utc(value, BEIJING) if value.tzinfo is None else to_utc(value)
    text = str(value).strip()
    if not text:
        raise TimeParseError("as_of 为空", value)
    try:
        moment, _ = parse_time(text, BEIJING)
    except TimeParseError as exc:
        raise TimeParseError(f"as_of 无法解析：{exc.reason}", value) from exc
    return moment


# --------------------------------------------------------------------------- #
# 数据质量统计
# --------------------------------------------------------------------------- #
@dataclass
class TimeQuality:
    """按数据源累计的时间解析质量，用于生成 JSON 报告（不含正文）。"""

    source: str
    total: int = 0
    parsed_published: int = 0
    date_only: int = 0
    time_unknown: int = 0
    invalid: int = 0
    date_mismatch: int = 0
    collected_before_published: int = 0
    estimated_available: int = 0
    strict_excluded: int = 0
    samples: list[dict[str, object]] = field(default_factory=list)

    def sample(self, record_id: str, reason: str, extras: dict[str, object] | None = None) -> None:
        """保留少量可定位问题的样例（最多 20 条），不写正文。"""
        if len(self.samples) >= 20:
            return
        payload: dict[str, object] = {"id": record_id, "reason": reason}
        if extras:
            payload.update(extras)
        self.samples.append(payload)

    def to_dict(self) -> dict[str, object]:
        return {
            "source": self.source,
            "total": self.total,
            "parsed_published": self.parsed_published,
            "date_only": self.date_only,
            "time_unknown": self.time_unknown,
            "invalid": self.invalid,
            "date_mismatch": self.date_mismatch,
            "collected_before_published": self.collected_before_published,
            "estimated_available": self.estimated_available,
            "strict_excluded": self.strict_excluded,
            "samples": self.samples,
        }


def precision_is_coarse(precision: str | None, threshold: str = PRECISION_MINUTE) -> bool:
    """精度低于阈值（例如只有日期）时视为粗糙，需要保守处理。"""
    return precision_rank(precision or PRECISION_UNKNOWN) < precision_rank(threshold)


def zone_of(name: str | None) -> ZoneInfo | None:
    return get_zone(name)
