"""Calendar API 的测试（使用 TestClient 与临时 SQLite，不接触正式库）。"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import calendar_router
from app.calendar_repository import CalendarRepository
from app.calendar_service import CalendarService
from app.errors import register_exception_handlers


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


@pytest.fixture
def client(tmp_path):
    repository = CalendarRepository(tmp_path / "cal.db")
    repository.init_schema()
    repository.import_rows(
        [
            _row(date="2012-01-02", time="9:00", name="指标A", country=601),
            _row(date="2012-01-02", time="10:00", name="指标B", country=601),
            _row(date="2012-01-03", time="8:00", name="指标A", country=602),
            _row(date="2012-01-04", time="9:30", name="指标A", country=601),
        ]
    )
    app = FastAPI()
    app.state.calendar_service = CalendarService(repository)
    app.include_router(calendar_router)
    register_exception_handlers(app)
    return TestClient(app)


def test_events_200(client):
    response = client.get("/api/v1/economic-calendar/events")
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 4
    assert len(payload["items"]) == 4


def test_date_range(client):
    response = client.get(
        "/api/v1/economic-calendar/events", params={"start": "2012-01-03", "end": "2012-01-04"}
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 2


def test_country_filter(client):
    response = client.get("/api/v1/economic-calendar/events", params={"home_country": 602})
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 1
    assert payload["items"][0]["home_country"] == 602


def test_indicator_filter(client):
    response = client.get("/api/v1/economic-calendar/events", params={"indicator": "指标A"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 3


def test_pagination(client):
    response = client.get("/api/v1/economic-calendar/events", params={"limit": 2, "offset": 1})
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 4
    assert len(payload["items"]) == 2


def test_empty_result(client):
    response = client.get(
        "/api/v1/economic-calendar/events", params={"start": "2015-01-01", "end": "2015-12-31"}
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 0
    assert payload["items"] == []


def test_invalid_date_4xx(client):
    response = client.get("/api/v1/economic-calendar/events", params={"start": "not-a-date"})
    assert response.status_code == 400


def test_start_after_end_400(client):
    response = client.get(
        "/api/v1/economic-calendar/events", params={"start": "2012-01-04", "end": "2012-01-02"}
    )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_DATE_RANGE"


def test_invalid_limit_4xx(client):
    response = client.get("/api/v1/economic-calendar/events", params={"limit": 2000})
    assert response.status_code == 400


def test_invalid_offset_4xx(client):
    response = client.get("/api/v1/economic-calendar/events", params={"offset": -1})
    assert response.status_code == 400


def test_no_conflict_with_other_routers():
    from app.api import calendar_router, futures_router, indicator_router, market_router

    indicator_paths = {route.path for route in indicator_router.routes}
    assert "/api/v1/economic-indicators/{indicator_id}/series" in indicator_paths

    market_paths = {route.path for route in market_router.routes}
    assert "/api/v1/market/indicators" in market_paths

    futures_paths = {route.path for route in futures_router.routes}
    assert "/api/v1/futures/turnover" in futures_paths

    calendar_paths = {route.path for route in calendar_router.routes}
    assert "/api/v1/economic-calendar/events" in calendar_paths
