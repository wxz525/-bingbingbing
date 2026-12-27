"""经济日历业务 Service。

将 CalendarRepository 的查询结果组装为 API 响应模型，保留原始业务字段：
home_country 保持原始数字代码，indicator_former/forecast/fact 及其
former_raw/forecast_raw/fact_raw 原始文本原样透传，不做数值猜测或单位换算。
"""
from __future__ import annotations

from typing import Any

from app.calendar_repository import CalendarRepository
from app.config import get_settings
from app.schemas import CalendarEventItem, CalendarEventsResponse
from app.time_policy import planned_release
from app.time_utils import beijing_text, utc_iso


class CalendarService:
    """经济日历事件的查询业务逻辑。"""

    def __init__(self, repository: CalendarRepository) -> None:
        self._repository = repository

    @staticmethod
    def _with_time_policy(row: dict[str, Any]) -> dict[str, Any]:
        """补充事件的时间口径字段。

        只做“从现有字段推导”，不改原始 occur_date / occur_time / occur_datetime，
        也不把计划公布时间当成实际公布时间。
        """
        source_timezone = (getattr(get_settings(), "calendar_source_timezone", "") or "").strip() or None
        release = planned_release(
            row.get("occur_datetime"),
            source_timezone,
            allow_estimated=bool(getattr(get_settings(), "calendar_allow_estimated_available", False)),
        )
        payload = dict(row)
        payload.update(
            source_timezone=release.timezone_name,
            time_precision=release.time_precision,
            planned_at=utc_iso(release.planned_at) if release.planned_at else None,
            planned_at_beijing=beijing_text(release.planned_at),
            actual_published_at=utc_iso(release.actual_published_at) if release.actual_published_at else None,
            available_at=utc_iso(release.available_at) if release.available_at else None,
            available_at_beijing=beijing_text(release.available_at),
            estimated_available_at=(
                utc_iso(release.estimated_available_at) if release.estimated_available_at else None
            ),
            forecast_available_at=(
                utc_iso(release.forecast_available_at) if release.forecast_available_at else None
            ),
            time_quality=release.quality,
            availability_basis="actual_published_time" if release.available_at else "unknown",
            time_note=release.note,
        )
        return payload

    def query_events(
        self,
        start: str | None = None,
        end: str | None = None,
        home_country: int | None = None,
        indicator: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> CalendarEventsResponse:
        """按日期范围 / 国家 / 指标名称分页查询经济日历事件。"""
        rows = self._repository.query_events(
            start, end, home_country, indicator, limit, offset
        )
        total = self._repository.count_events(start, end, home_country, indicator)
        items = [CalendarEventItem(**self._with_time_policy(row)) for row in rows]
        return CalendarEventsResponse(
            items=items,
            total=total,
            limit=limit,
            offset=offset,
        )
