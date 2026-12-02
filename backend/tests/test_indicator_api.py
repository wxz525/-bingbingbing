"""Indicator API 的测试（使用 TestClient 与临时 SQLite，不接触正式库）。"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import indicator_router
from app.errors import register_exception_handlers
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
def client(tmp_path):
    repository = IndicatorRepository(tmp_path / "indicator.db")
    repository.init_schema()
    repository.import_data(_metadata(), _observations())
    app = FastAPI()
    app.state.indicator_service = IndicatorService(repository)
    app.include_router(indicator_router)
    register_exception_handlers(app)
    return TestClient(app)


def test_list_200(client):
    response = client.get("/api/v1/economic-indicators")
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 2
    assert len(payload["items"]) == 2
    assert payload["items"][0]["sheet_code"] == "X01"
    assert payload["items"][0]["semantic_status"] == "unknown"


def test_list_pagination(client):
    response = client.get("/api/v1/economic-indicators", params={"limit": 1, "offset": 0})
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 2
    assert len(payload["items"]) == 1


def test_series_200(client):
    response = client.get("/api/v1/economic-indicators/1/series")
    assert response.status_code == 200
    payload = response.json()
    assert payload["indicator_id"] == 1
    assert payload["total"] == 3
    assert [item["trade_date"] for item in payload["items"]] == ["2023-01-01", "2023-01-02", "2023-01-03"]


def test_series_date_range(client):
    response = client.get(
        "/api/v1/economic-indicators/1/series",
        params={"start": "2023-01-02", "end": "2023-01-03"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 2
    assert [item["trade_date"] for item in payload["items"]] == ["2023-01-02", "2023-01-03"]


def test_series_pagination(client):
    response = client.get("/api/v1/economic-indicators/1/series", params={"limit": 2, "offset": 1})
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 3
    assert len(payload["items"]) == 2


def test_series_404(client):
    response = client.get("/api/v1/economic-indicators/9999/series")
    assert response.status_code == 404
    payload = response.json()
    assert payload["code"] == "INDICATOR_NOT_FOUND"


def test_invalid_date_4xx(client):
    response = client.get("/api/v1/economic-indicators/1/series", params={"start": "not-a-date"})
    assert response.status_code == 400


def test_invalid_indicator_id_4xx(client):
    response = client.get("/api/v1/economic-indicators/abc/series")
    assert response.status_code == 400


def test_invalid_limit_4xx(client):
    response = client.get("/api/v1/economic-indicators", params={"limit": 0})
    assert response.status_code == 400


def test_market_indicators_unaffected():
    from app.api import market_router

    market_paths = {route.path for route in market_router.routes}
    assert "/api/v1/market/indicators" in market_paths
    assert "/api/v1/market/indicators/{key}" in market_paths


def test_futures_unaffected():
    from app.api import futures_router

    futures_paths = {route.path for route in futures_router.routes}
    assert "/api/v1/futures/turnover" in futures_paths
    assert "/api/v1/futures/turnover/{trade_date}" in futures_paths
