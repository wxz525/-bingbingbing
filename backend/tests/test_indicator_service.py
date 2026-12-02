"""IndicatorService 的单元测试（使用临时 SQLite，不接触正式 indicator.db）。"""
from __future__ import annotations

from datetime import date

import pytest

from app.errors import IndicatorNotFound
from app.indicator_repository import IndicatorRepository
from app.indicator_service import IndicatorService


def _metadata():
    return [
        ("X01", "序列1", "X01-序列1", None, None, None, None, None, "unknown", "2023-01-01", "2023-01-03", 3),
        ("X01", "序列2", "X01-序列2", None, None, None, None, None, "unknown", "2023-01-01", "2023-01-03", 2),
    ]


def _observations():
    return [
        ("X01", "序列1", "2023-01-01", 1.0),
        ("X01", "序列1", "2023-01-02", 2.0),
        ("X01", "序列1", "2023-01-03", 3.0),
        ("X01", "序列2", "2023-01-01", 10.0),
        ("X01", "序列2", "2023-01-03", 30.0),
    ]


@pytest.fixture
def service(tmp_path):
    repository = IndicatorRepository(tmp_path / "indicator.db")
    repository.init_schema()
    repository.import_data(_metadata(), _observations())
    return IndicatorService(repository)


def test_list_indicators(service):
    response = service.list_indicators()
    assert response.total == 2
    assert len(response.items) == 2
    assert response.items[0].sheet_code == "X01"
    assert response.items[0].seq_name == "序列1"


def test_list_indicators_pagination(service):
    response = service.list_indicators(limit=1, offset=0)
    assert response.total == 2
    assert len(response.items) == 1
    assert response.items[0].seq_name == "序列1"


def test_list_indicators_metadata_fields(service):
    item = service.list_indicators().items[0]
    assert item.indicator_id == 1
    assert item.sheet_code == "X01"
    assert item.seq_name == "序列1"
    assert item.display_name == "X01-序列1"
    assert item.start_date == "2023-01-01"
    assert item.end_date == "2023-01-03"
    assert item.row_count == 3


def test_get_series(service):
    indicator_id = service.list_indicators().items[0].indicator_id
    response = service.get_series(indicator_id)
    assert response.indicator_id == indicator_id
    assert response.total == 3
    assert [p.trade_date for p in response.items] == [date(2023, 1, 1), date(2023, 1, 2), date(2023, 1, 3)]
    assert [p.value for p in response.items] == [1.0, 2.0, 3.0]


def test_get_series_date_range(service):
    indicator_id = service.list_indicators().items[0].indicator_id
    response = service.get_series(indicator_id, start="2023-01-02", end="2023-01-03")
    assert response.total == 2
    assert [p.trade_date for p in response.items] == [date(2023, 1, 2), date(2023, 1, 3)]


def test_get_series_pagination(service):
    indicator_id = service.list_indicators().items[0].indicator_id
    response = service.get_series(indicator_id, limit=2, offset=1)
    assert response.total == 3
    assert len(response.items) == 2
    assert [p.trade_date for p in response.items] == [date(2023, 1, 2), date(2023, 1, 3)]


def test_get_series_not_found(service):
    with pytest.raises(IndicatorNotFound):
        service.get_series(9999)


def test_unknown_semantic_status_preserved(service):
    for item in service.list_indicators().items:
        assert item.semantic_status == "unknown"
        assert item.indicator_name is None
        assert item.unit is None
        assert item.country is None
        assert item.frequency is None
        assert item.source_name is None
