"""经济日历业务 Service。

将 CalendarRepository 的查询结果组装为 API 响应模型，保留原始业务字段：
home_country 保持原始数字代码，indicator_former/forecast/fact 及其
former_raw/forecast_raw/fact_raw 原始文本原样透传，不做数值猜测或单位换算。
"""
from __future__ import annotations

from app.calendar_repository import CalendarRepository
from app.schemas import CalendarEventItem, CalendarEventsResponse


class CalendarService:
    """经济日历事件的查询业务逻辑。"""

    def __init__(self, repository: CalendarRepository) -> None:
        self._repository = repository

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
        items = [CalendarEventItem(**row) for row in rows]
        return CalendarEventsResponse(
            items=items,
            total=total,
            limit=limit,
            offset=offset,
        )
