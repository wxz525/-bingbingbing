"""统一时间处理工具。

设计原则（与 docs/time-handling.md 对应）：

1. 存储统一使用 UTC 文本 ``YYYY-MM-DDTHH:MM:SSZ``，字典序即时间序，便于 SQLite 比较与索引。
2. 解析不依赖运行机器的本地时区：任何不带时区的时间都必须显式给出 ``source_tz``。
3. 解析失败返回 ``None`` 并带上原因，绝不回退成“当前时间”或 1970-01-01。
4. 时间精度（``time_precision``）描述原始数据精度，与“推定的可用时间”分开记录。
5. 只有日期时，可用时间按保守规则推到次日零点，并标记 ``date_conservative``，
   但精度仍记为 ``date``，不伪造时分秒。

本模块只做时间本身的换算，不涉及任何业务表结构。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

UTC = timezone.utc
BEIJING = ZoneInfo("Asia/Shanghai")

# 时间精度常量（与前端、文档共用同一套取值）
PRECISION_MILLISECOND = "millisecond"
PRECISION_SECOND = "second"
PRECISION_MINUTE = "minute"
PRECISION_DATE = "date"
PRECISION_UNKNOWN = "unknown"

_PRECISION_RANK = {
    PRECISION_MILLISECOND: 4,
    PRECISION_SECOND: 3,
    PRECISION_MINUTE: 2,
    PRECISION_DATE: 1,
    PRECISION_UNKNOWN: 0,
}

# 可用时间来源（available_at 的推定依据）
BASIS_PUBLISHED = "published_time"           # 由可信发布时间直接得到
BASIS_OBSERVED = "historical_observed_time"  # 由历史首次采集时间兜底
BASIS_DATE = "date_conservative"             # 只有日期，推到次日零点
BASIS_SCHEDULE = "scheduled_release_rule"    # 按固定发布/收盘规则推定
BASIS_UNKNOWN = "unknown"                    # 无法确定

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_INT_RE = re.compile(r"^[+-]?\d+$")
_ISO_RE = re.compile(
    r"^(?P<date>\d{4}-\d{2}-\d{2})"
    r"(?:[T ](?P<hour>\d{2}):(?P<minute>\d{2})"
    r"(?::(?P<second>\d{2})(?:\.(?P<frac>\d{1,6}))?)?"
    r"(?P<tz>Z|[+-]\d{2}:?\d{2})?)?$"
)


class TimeParseError(ValueError):
    """时间解析失败。``reason`` 用于数据质量统计。"""

    def __init__(self, reason: str, raw: Any = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.raw = raw


def get_zone(name: str | None) -> ZoneInfo | None:
    """按 IANA 名称取时区；未知名称返回 ``None``，不做静默兜底。"""
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def utc_now() -> datetime:
    return datetime.now(tz=UTC)


def to_utc(moment: datetime, source_tz: ZoneInfo | None = None) -> datetime:
    """把带时区的时间转成 UTC；不带时区时按 ``source_tz`` 解释。

    不带时区且未给出 ``source_tz`` 时抛 ``TimeParseError``，避免误用本机时区。
    """
    if moment.tzinfo is None:
        if source_tz is None:
            raise TimeParseError("缺少时区，无法解释无时区时间", moment)
        aware = _attach_local(moment, source_tz)
    else:
        aware = moment
    return aware.astimezone(UTC)


def _attach_local(moment: datetime, zone: ZoneInfo) -> datetime:
    """把无时区的本地时间绑定时区，并显式处理夏令时缺口与歧义。

    - 缺口（春季拨快造成的“不存在的本地时间”）：抛错，不静默产生错误时间。
    - 歧义（秋季拨慢造成的“出现两次的本地时间”）：同样抛错。
      这种本地时间对应两个不同的 UTC 时刻，任选一个都可能让历史数据提前可用，
      必须由数据源提供明确偏移（或直接给 UTC 时间）后才能入库。
    """
    first = moment.replace(tzinfo=zone, fold=0)
    second = moment.replace(tzinfo=zone, fold=1)
    if first.utcoffset() == second.utcoffset():
        return first
    # 两个 fold 的偏移不同：要么是歧义时间，要么落在不存在的缺口里
    round_trip = first.astimezone(UTC).astimezone(zone).replace(tzinfo=None)
    if round_trip != moment:
        raise TimeParseError("本地时间不存在（夏令时缺口）", moment)
    raise TimeParseError("本地时间存在夏令时歧义，需要数据源提供明确 UTC 偏移", moment)


def utc_iso(moment: datetime, precision: str = PRECISION_MILLISECOND) -> str:
    """统一存储格式：固定毫秒 UTC 文本 ``2024-05-10T07:00:00.000Z``。

    固定宽度保证 SQLite 文本比较与时间比较等价。不足毫秒的部分**向下截断**，
    绝不向上取整，避免把还没到的时刻提前当作可用时间。
    存储格式统一不代表原始精度：原始精度仍记录在 ``time_precision`` 中。
    """
    aware = moment.astimezone(UTC)
    return aware.strftime("%Y-%m-%dT%H:%M:%S.") + f"{aware.microsecond // 1000:03d}Z"


def parse_utc_text(text: str | None) -> datetime | None:
    """解析本模块写出的 UTC 文本（也接受带偏移的 ISO 字符串）。"""
    if not text:
        return None
    value = str(text).strip()
    if not value:
        return None
    try:
        return to_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except (ValueError, TimeParseError):
        return None


def beijing_text(moment: datetime | str | None) -> str | None:
    """UTC 转北京时间的可读文本（页面展示用，不写回数据库）。"""
    if moment is None:
        return None
    parsed = parse_utc_text(moment) if isinstance(moment, str) else moment
    if parsed is None:
        return None
    return parsed.astimezone(BEIJING).strftime("%Y-%m-%d %H:%M:%S")


def unix_to_utc(value: int | float) -> tuple[datetime, str]:
    """Unix 秒/毫秒时间戳转 UTC，按位数识别精度。"""
    number = float(value)
    if not number == number or number in (float("inf"), float("-inf")):
        raise TimeParseError("时间戳非法", value)
    if 1_000_000_000_000 <= number <= 9_999_999_999_999:
        return datetime.fromtimestamp(number / 1000, tz=UTC), PRECISION_MILLISECOND
    if 1_000_000_000 <= number <= 9_999_999_999:
        return datetime.fromtimestamp(number, tz=UTC), PRECISION_SECOND
    try:
        return datetime.fromtimestamp(number, tz=UTC), PRECISION_SECOND
    except (OverflowError, OSError, ValueError) as exc:  # 超出 datetime 范围
        raise TimeParseError("时间戳超出可表示范围", value) from exc


def parse_time(
    value: Any,
    source_tz: str | ZoneInfo | None,
) -> tuple[datetime, str]:
    """把任意原始时间解析成 ``(UTC datetime, time_precision)``。

    支持：Unix 秒/毫秒、带偏移的 ISO、'YYYY-MM-DD HH:MM:SS'、'YYYY-MM-DD HH:MM'、纯日期。
    无法解析时抛 ``TimeParseError``，由调用方记录原因。
    """
    if value is None:
        raise TimeParseError("空值")
    if isinstance(value, bool):
        raise TimeParseError("布尔值不能作为时间", value)
    zone = source_tz if isinstance(source_tz, ZoneInfo) else get_zone(source_tz)

    if isinstance(value, datetime):
        precision = _precision_of_datetime(value)
        return to_utc(value, zone), precision
    if isinstance(value, date):
        return to_utc(datetime(value.year, value.month, value.day), zone), PRECISION_DATE
    if isinstance(value, (int, float)):
        return unix_to_utc(value)

    text = str(value).strip()
    if not text:
        raise TimeParseError("空字符串")
    if _INT_RE.fullmatch(text) and len(text.lstrip("+-")) >= 10:
        return unix_to_utc(float(text))

    match = _ISO_RE.fullmatch(text)
    if match is None:
        raise TimeParseError("无法识别的时间格式", value)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise TimeParseError("日期或时间数值越界", value) from exc
    precision = _precision_of_text(text)
    if parsed.tzinfo is None:
        if zone is None:
            raise TimeParseError("无时区时间缺少 source_tz", value)
        parsed = _attach_local(parsed, zone)
    return parsed.astimezone(UTC), precision


def _precision_of_datetime(moment: datetime) -> str:
    if moment.microsecond:
        return PRECISION_MILLISECOND
    if moment.second:
        return PRECISION_SECOND
    if moment.minute or moment.hour:
        return PRECISION_MINUTE
    return PRECISION_DATE


def _precision_of_text(text: str) -> str:
    match = _ISO_RE.fullmatch(text)
    if match is None:
        return PRECISION_UNKNOWN
    if match.group("second"):
        return PRECISION_MILLISECOND if match.group("frac") else PRECISION_SECOND
    if match.group("hour"):
        return PRECISION_MINUTE
    return PRECISION_DATE


def precision_rank(precision: str | None) -> int:
    return _PRECISION_RANK.get(precision or PRECISION_UNKNOWN, 0)


def lower_precision(left: str, right: str) -> str:
    """取两者中较粗的精度（用于合并多个来源时间时如实描述精度）。"""
    return left if precision_rank(left) <= precision_rank(right) else right


def date_only_available(day: date | str, zone: ZoneInfo | None = None) -> datetime:
    """只有日期时的保守可用时间：次日零点（本地时区）。

    “当天尚未结束就不能假设整天的信息已知”，因此宁可晚一天，也不提前使用。
    """
    parsed = date.fromisoformat(day) if isinstance(day, str) else day
    target_zone = zone or BEIJING
    return to_utc(datetime(parsed.year, parsed.month, parsed.day) + timedelta(days=1), target_zone)


@dataclass(frozen=True)
class ResolvedTime:
    """一条原始时间字段的解析结果，供数据质量统计与入库。"""

    raw: Any
    utc: datetime | None
    precision: str
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.utc is not None

    def iso(self) -> str | None:
        return utc_iso(self.utc, self.precision) if self.utc else None


def resolve(
    value: Any,
    source_tz: str | ZoneInfo | None,
    *,
    default_precision: str = PRECISION_UNKNOWN,
) -> ResolvedTime:
    """解析单字段并把失败原因收进 ``ResolvedTime``，不抛异常。"""
    try:
        moment, precision = parse_time(value, source_tz)
    except TimeParseError as exc:
        precision = _precision_from_raw(value) or default_precision
        return ResolvedTime(raw=value, utc=None, precision=precision, error=exc.reason)
    return ResolvedTime(raw=value, utc=moment, precision=precision)


def _precision_from_raw(value: Any) -> str | None:
    """解析失败但能从句型判断精度时（例如 '2023-08-31 25:00'）仍如实记录。"""
    if isinstance(value, str):
        text = value.strip()
        if _DATE_RE.fullmatch(text):
            return PRECISION_DATE
        if text.count(":") == 2:
            return PRECISION_SECOND
        if text.count(":") == 1:
            return PRECISION_MINUTE
    return None


def date_trade_alignment(moment: datetime, zone: ZoneInfo) -> date:
    """把 UTC 时刻投影到指定市场的自然日，用于“信息归到哪个交易日”。"""
    return moment.astimezone(zone).date()
