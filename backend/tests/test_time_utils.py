"""时间工具与口径策略的单元测试。

覆盖：Unix 秒/毫秒、时区换算、夏令时缺口与歧义、精度识别、固定毫秒存储格式、
只有日期的保守规则、as_of 严格解析、行情收盘可用时间、宏观计划/实际公布时间。
"""
from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from app.time_policy import (
    NEWS_MODE_OBSERVED,
    NewsTimePolicy,
    date_source_available,
    market_available_at,
    news_available_at,
    parse_as_of,
    planned_release,
)
from app.time_utils import (
    BASIS_DATE,
    BASIS_PUBLISHED,
    BEIJING,
    PRECISION_DATE,
    PRECISION_MILLISECOND,
    PRECISION_SECOND,
    TimeParseError,
    beijing_text,
    date_only_available,
    parse_time,
    resolve,
    utc_iso,
)


def test_unix_seconds_to_utc_and_beijing() -> None:
    moment, precision = parse_time("1693471076", "UTC")
    assert precision == PRECISION_SECOND
    assert utc_iso(moment) == "2023-08-31T08:37:56.000Z"
    assert beijing_text(moment) == "2023-08-31 16:37:56"


def test_unix_milliseconds() -> None:
    moment, precision = parse_time(1693471076123, "UTC")
    assert precision == PRECISION_MILLISECOND
    assert utc_iso(moment) == "2023-08-31T08:37:56.123Z"


def test_storage_format_is_fixed_width_milliseconds() -> None:
    """固定毫秒宽度才能让 SQLite 文本比较等价于时间比较。"""
    seconds, _ = parse_time("2024-05-10 15:00:00", "Asia/Shanghai")
    millis, _ = parse_time("2024-05-10T07:00:00.500Z", None)
    text_seconds = utc_iso(seconds)
    text_millis = utc_iso(millis)
    assert len(text_seconds) == len(text_millis) == 24
    assert text_seconds == "2024-05-10T07:00:00.000Z"
    # 同一秒内：500ms 的可用时间必须排在 000ms 之后，文本比较与时间比较一致
    assert text_millis > text_seconds
    assert not (text_millis <= text_seconds)
    assert text_millis <= utc_iso(millis)


def test_sub_millisecond_is_truncated_not_rounded_up() -> None:
    """不足毫秒向下截断，避免把未到的时刻提前当作可用。"""
    moment = datetime(2024, 5, 10, 7, 0, 0, 999999, tzinfo=timezone.utc)
    assert utc_iso(moment) == "2024-05-10T07:00:00.999Z"


def test_offset_and_utc_compare_consistently() -> None:
    with_offset, _ = parse_time("2024-05-10T15:00:00+08:00", None)
    with_z, _ = parse_time("2024-05-10T07:00:00Z", None)
    assert utc_iso(with_offset) == utc_iso(with_z) == "2024-05-10T07:00:00.000Z"


def test_naive_datetime_requires_timezone() -> None:
    with pytest.raises(TimeParseError):
        parse_time(datetime(2024, 5, 10, 10, 0), None)


def test_naive_datetime_uses_explicit_timezone() -> None:
    moment, precision = parse_time("2024-05-10 10:00:00", "Asia/Shanghai")
    assert utc_iso(moment) == "2024-05-10T02:00:00.000Z"
    assert precision == PRECISION_SECOND
    # 不同市场各自时区，不是固定减 8 小时
    ny, _ = parse_time("2024-05-10 10:00:00", "America/New_York")
    assert utc_iso(ny) == "2024-05-10T14:00:00.000Z"


def test_us_dst_offsets() -> None:
    winter, _ = parse_time("2024-01-10 09:30:00", "America/New_York")
    summer, _ = parse_time("2024-07-10 09:30:00", "America/New_York")
    assert utc_iso(winter) == "2024-01-10T14:30:00.000Z"  # 冬令时 UTC-5
    assert utc_iso(summer) == "2024-07-10T13:30:00.000Z"  # 夏令时 UTC-4


def test_nonexistent_local_time_is_rejected() -> None:
    # 2024-03-10 02:30 在纽约不存在（拨快一小时）
    with pytest.raises(TimeParseError):
        parse_time("2024-03-10 02:30:00", "America/New_York")


def test_ambiguous_local_time_is_rejected() -> None:
    # 2024-11-03 01:30 在纽约出现两次，缺少偏移时不能替数据源做选择
    with pytest.raises(TimeParseError):
        parse_time("2024-11-03 01:30:00", "America/New_York")


def test_ambiguous_time_with_explicit_offset_is_accepted() -> None:
    first, _ = parse_time("2024-11-03T01:30:00-04:00", None)
    second, _ = parse_time("2024-11-03T01:30:00-05:00", None)
    assert utc_iso(first) == "2024-11-03T05:30:00.000Z"
    assert utc_iso(second) == "2024-11-03T06:30:00.000Z"


def test_date_only_precision_and_conservative_available() -> None:
    moment, precision = parse_time("2024-05-10", "Asia/Shanghai")
    assert precision == PRECISION_DATE
    available = date_only_available(date(2024, 5, 10), BEIJING)
    assert utc_iso(available) == "2024-05-10T16:00:00.000Z"  # 北京时间 5/11 00:00
    assert moment < available


def test_invalid_time_kept_as_error_not_now() -> None:
    broken = resolve("2024-13-45 99:99:99", "Asia/Shanghai")
    assert broken.utc is None
    assert broken.error
    assert resolve("", "Asia/Shanghai").utc is None


def test_news_availability_published_beats_date() -> None:
    published, precision = parse_time("2023-08-31 16:37:56", "Asia/Shanghai")
    result = news_available_at(published, precision)
    assert result.available_at == published
    assert result.basis == BASIS_PUBLISHED


def test_news_availability_observed_mode_uses_later_collected() -> None:
    published, precision = parse_time("2023-08-31 16:37:56", "Asia/Shanghai")
    collected, _ = parse_time("2023-08-31 16:45:00", "Asia/Shanghai")
    result = news_available_at(
        published, precision, collected, policy=NewsTimePolicy(mode=NEWS_MODE_OBSERVED)
    )
    assert result.available_at == collected


def test_news_availability_date_only_is_next_midnight() -> None:
    result = news_available_at(None, PRECISION_DATE, None, date(2024, 5, 10))
    assert result.basis == BASIS_DATE
    assert utc_iso(result.available_at) == "2024-05-10T16:00:00.000Z"


def test_parse_as_of_strictness() -> None:
    assert parse_as_of(None) is None
    assert utc_iso(parse_as_of("2024-05-10")) == "2024-05-09T16:00:00.000Z"
    assert utc_iso(parse_as_of("2024-05-10 15:00:00")) == "2024-05-10T07:00:00.000Z"
    assert utc_iso(parse_as_of("2024-05-10T07:00:00Z")) == "2024-05-10T07:00:00.000Z"
    for invalid in ("", "   ", "invalid", "2024-02-30", "2024-05-10 25:00:00", "2024-05-10T07:00:00+99:00"):
        with pytest.raises(TimeParseError):
            parse_as_of(invalid)


def test_market_close_rules() -> None:
    a_share = market_available_at("2024-05-10", "上交所交易日")
    assert utc_iso(a_share.available_at) == "2024-05-10T07:00:00.000Z"  # 15:00 北京收盘
    assert a_share.quality == "exact"
    us = market_available_at("2024-07-10", "TradingCalendar=NYSE")
    assert utc_iso(us.available_at) == "2024-07-10T20:00:00.000Z"  # 16:00 纽约（夏令时）
    unknown = market_available_at("2024-05-10", "未配置的日历")
    assert unknown.available_at is None
    assert unknown.quality == "unknown"


def test_market_close_conservative_bond() -> None:
    bond = market_available_at("2024-05-10", "中债公布日")
    assert bond.basis == BASIS_DATE
    assert utc_iso(bond.available_at) == "2024-05-10T16:00:00.000Z"


def test_planned_release_separates_planned_and_available() -> None:
    unknown = planned_release("2024-05-10 20:30", "")
    assert unknown.planned_at is None
    assert unknown.available_at is None
    assert unknown.quality == "unknown"

    known = planned_release("2024-05-10 20:30", "Asia/Shanghai")
    # 计划时间已知，但实际公布时间未知 → 严格口径仍不可用
    assert utc_iso(known.planned_at) == "2024-05-10T12:30:00.000Z"
    assert known.actual_published_at is None
    assert known.available_at is None
    assert known.quality == "estimated"
    assert known.estimated_available_at is None  # 默认不给探索性估算

    exploratory = planned_release("2024-05-10 20:30", "Asia/Shanghai", allow_estimated=True)
    assert exploratory.estimated_available_at == exploratory.planned_at
    assert exploratory.available_at is None


def test_date_source_available_for_reports() -> None:
    available = date_source_available("2024-05-02")
    assert utc_iso(available.available_at) == "2024-05-02T16:00:00.000Z"


def test_beijing_text_of_utc_string() -> None:
    assert beijing_text("2024-05-10T08:37:56Z") == "2024-05-10 16:37:56"
    assert beijing_text("2024-05-10T08:37:56.500Z") == "2024-05-10 16:37:56"
    assert beijing_text(None) is None
