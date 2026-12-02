"""宏观指标业务 Service。

将 IndicatorRepository 的查询结果组装为 API 响应模型，忠实反映数据库内容：
未知的业务语义（indicator_name / unit / country / frequency / source_name 为 NULL、
semantic_status='unknown'）原样保留，不做任何猜测或单位换算。
"""
from __future__ import annotations

from datetime import date

from app.errors import IndicatorNotFound
from app.indicator_repository import IndicatorRepository
from app.schemas import (
    IndicatorListResponse,
    IndicatorMeta,
    IndicatorSeriesPoint,
    IndicatorSeriesResponse,
)


class IndicatorService:
    """宏观指标元数据与时间序列的查询业务逻辑。"""

    def __init__(self, repository: IndicatorRepository) -> None:
        self._repository = repository

    def list_indicators(
        self,
        limit: int | None = None,
        offset: int = 0,
    ) -> IndicatorListResponse:
        """返回指标元数据列表，支持 limit / offset 分页。"""
        rows = self._repository.list_indicators()
        total = len(rows)
        begin = offset
        stop = begin + limit if limit is not None else None
        page = rows[begin:stop]
        items = [IndicatorMeta(**row) for row in page]
        return IndicatorListResponse(
            items=items,
            total=total,
            limit=limit,
            offset=offset,
        )

    def get_series(
        self,
        indicator_id: int,
        start: str | None = None,
        end: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> IndicatorSeriesResponse:
        """按 indicator_id 查询时间序列，支持日期过滤与分页。"""
        if self._find_indicator(indicator_id) is None:
            raise IndicatorNotFound()
        rows = self._repository.get_series(indicator_id, start, end)
        total = len(rows)
        begin = offset
        stop = begin + limit if limit is not None else None
        page = rows[begin:stop]
        items = [
            IndicatorSeriesPoint(
                trade_date=date.fromisoformat(row["trade_date"]),
                value=row["value"],
            )
            for row in page
        ]
        return IndicatorSeriesResponse(
            indicator_id=indicator_id,
            items=items,
            total=total,
            limit=limit,
            offset=offset,
        )

    def _find_indicator(self, indicator_id: int) -> dict | None:
        for row in self._repository.list_indicators():
            if row["indicator_id"] == indicator_id:
                return row
        return None
