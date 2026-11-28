"""FuturesTurnoverService 的单元测试（使用临时 SQLite，不接触正式 futures.db）。"""
from __future__ import annotations

from datetime import date

import pytest

from app.errors import FuturesTurnoverNotFound
from app.futures_turnover_repository import FuturesTurnoverRepository
from app.futures_turnover_service import FuturesTurnoverService


def _row(date_text: str, turnover: float) -> dict:
    return {"日期": date_text, "成交额（万亿元）": turnover}


@pytest.fixture
def service(tmp_path):
    repository = FuturesTurnoverRepository(tmp_path / "futures.db")
    repository.init_schema()
    repository.import_rows(
        [
            _row("2018-11-01", 0.846019440655),
            _row("2018-11-02", 1.01659204334),
            _row("2018-11-05", 0.756377029385),
        ]
    )
    return FuturesTurnoverService(repository)


def test_list_all(service):
    response = service.list_turnover()
    assert response.total == 3
    assert len(response.items) == 3
    assert response.items[0].trade_date == date(2018, 11, 1)
    assert response.items[0].turnover == pytest.approx(0.846019440655)
    assert response.items[0].unit == "万亿元"


def test_list_date_range(service):
    response = service.list_turnover(start="2018-11-02", end="2018-11-05")
    assert response.total == 2
    assert [item.trade_date for item in response.items] == [date(2018, 11, 2), date(2018, 11, 5)]


def test_list_empty_result(service):
    response = service.list_turnover(start="2020-01-01", end="2020-12-31")
    assert response.total == 0
    assert response.items == []


def test_list_pagination(service):
    response = service.list_turnover(limit=2, offset=1)
    assert response.total == 3
    assert len(response.items) == 2
    assert [item.trade_date for item in response.items] == [date(2018, 11, 2), date(2018, 11, 5)]


def test_get_single(service):
    detail = service.get_turnover("2018-11-01")
    assert detail.trade_date == date(2018, 11, 1)
    assert detail.turnover == pytest.approx(0.846019440655)
    assert detail.unit == "万亿元"


def test_get_not_found(service):
    with pytest.raises(FuturesTurnoverNotFound):
        service.get_turnover("1999-01-01")


def test_unit_preserved(service):
    for item in service.list_turnover().items:
        assert item.unit == "万亿元"
