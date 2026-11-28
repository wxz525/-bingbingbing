"""商品期货日成交额业务 Service。

负责将 Repository 查询结果组装为 API 响应模型，保留成交额单位「万亿元」，
不做单位换算，不绕过 Repository 直接操作 SQLite。
"""
from __future__ import annotations

from datetime import date

from app.errors import FuturesTurnoverNotFound
from app.futures_turnover_repository import FuturesTurnoverRepository
from app.schemas import (
    FuturesTurnoverDetailResponse,
    FuturesTurnoverListResponse,
    FuturesTurnoverPoint,
)


class FuturesTurnoverService:
    """商品期货日成交额的查询业务逻辑。"""

    def __init__(self, repository: FuturesTurnoverRepository) -> None:
        self._repository = repository

    def list_turnover(
        self,
        start: str | None = None,
        end: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> FuturesTurnoverListResponse:
        """按日期范围查询成交额序列，支持 limit / offset 分页。

        数据量较小（约两千条），分页在内存中切片实现，仍完全经由
        Repository 的 query_series 读取，不直接操作 SQLite。
        """
        rows = self._repository.query_series(start, end)
        total = len(rows)
        begin = offset
        stop = begin + limit if limit is not None else None
        page = rows[begin:stop]
        items = [
            FuturesTurnoverPoint(
                trade_date=date.fromisoformat(row["trade_date"]),
                turnover=row["turnover"],
                unit=row["unit"],
            )
            for row in page
        ]
        return FuturesTurnoverListResponse(
            items=items,
            total=total,
            limit=limit,
            offset=offset,
        )

    def get_turnover(self, trade_date: str) -> FuturesTurnoverDetailResponse:
        """按交易日查询单条记录，不存在时抛出 404。"""
        row = self._repository.get_by_date(trade_date)
        if row is None:
            raise FuturesTurnoverNotFound()
        return FuturesTurnoverDetailResponse(
            trade_date=date.fromisoformat(row["trade_date"]),
            turnover=row["turnover"],
            unit=row["unit"],
        )
