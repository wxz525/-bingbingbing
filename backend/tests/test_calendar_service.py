"""CalendarService 的单元测试（使用临时 SQLite，不接触正式 calendar.db）。"""
from __future__ import annotations

import pytest

from app.calendar_repository import CalendarRepository
from app.calendar_service import CalendarService


def _row(
    date="2012-01-02",
    time="6:30",
    name="测试指标",
    country=601,
    former="52.0",
    forecast="52.5",
    fact="52.3",
):
    return {
        "IndicatorName": name,
        "OccurDate": f"{date} 00:00:00",
        "OccurTime": time,
        "HomeCountry": country,
        "IndicatorFormer": former,
        "IndicatorForecast": forecast,
        "IndicatorFact": fact,
    }


def _seed_rows():
    return [
        _row(date="2012-01-02", time="9:00", name="指标A", country=601),
        _row(date="2012-01-02", time="10:00", name="指标B", country=601),
        _row(date="2012-01-03", time="8:00", name="指标A", country=602),
        _row(date="2012-01-04", time="9:30", name="指标A", country=601),
    ]


@pytest.fixture
def service(tmp_path):
    repository = CalendarRepository(tmp_path / "cal.db")
    repository.init_schema()
    repository.import_rows(_seed_rows())
    return CalendarService(repository)


def test_query_all(service):
    response = service.query_events(limit=100)
    assert response.total == 4
    assert len(response.items) == 4


def test_query_date_range(service):
    response = service.query_events(start="2012-01-03", end="2012-01-04", limit=100)
    assert response.total == 2
    assert [e.occur_date for e in response.items] == ["2012-01-03", "2012-01-04"]


def test_query_country_filter(service):
    response = service.query_events(home_country=602, limit=100)
    assert response.total == 1
    assert response.items[0].home_country == 602


def test_query_indicator_filter(service):
    response = service.query_events(indicator="指标A", limit=100)
    assert response.total == 3
    assert all(e.indicator_name == "指标A" for e in response.items)


def test_query_pagination_and_total(service):
    response = service.query_events(limit=2, offset=1)
    assert response.total == 4
    assert len(response.items) == 2
    assert response.limit == 2
    assert response.offset == 1
    assert [e.occur_date for e in response.items] == ["2012-01-02", "2012-01-03"]


def test_query_empty_result(service):
    response = service.query_events(start="2015-01-01", end="2015-12-31", limit=100)
    assert response.total == 0
    assert response.items == []


def test_raw_values_preserved(tmp_path):
    repository = CalendarRepository(tmp_path / "cal2.db")
    repository.init_schema()
    repository.import_rows(
        [
            _row(
                date="2012-01-02", time="9:00", name="指标C", country=601,
                former="52.0(初值52.1)", forecast="0-0.1", fact="未公布",
            )
        ]
    )
    service = CalendarService(repository)
    response = service.query_events(indicator="指标C", limit=100)
    assert response.total == 1
    item = response.items[0]
    assert item.indicator_former == 52.0
    assert item.former_raw == "52.0(初值52.1)"
    assert item.forecast_raw == "0-0.1"
    assert item.fact_raw == "未公布"
    assert item.indicator_fact is None
