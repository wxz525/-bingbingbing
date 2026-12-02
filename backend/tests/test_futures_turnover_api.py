"""FuturesTurnover API 的测试（使用 TestClient 与临时 SQLite，不接触正式库）。"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import futures_router
from app.errors import register_exception_handlers
from app.futures_turnover_repository import FuturesTurnoverRepository
from app.futures_turnover_service import FuturesTurnoverService


def _row(date_text: str, turnover: float) -> dict:
    return {"日期": date_text, "成交额（万亿元）": turnover}


@pytest.fixture
def client(tmp_path):
    repository = FuturesTurnoverRepository(tmp_path / "futures.db")
    repository.init_schema()
    repository.import_rows(
        [
            _row("2018-11-01", 0.846019440655),
            _row("2018-11-02", 1.01659204334),
            _row("2018-11-05", 0.756377029385),
        ]
    )
    app = FastAPI()
    app.state.futures_service = FuturesTurnoverService(repository)
    app.include_router(futures_router)
    register_exception_handlers(app)
    return TestClient(app)


def test_list_series(client):
    response = client.get("/api/v1/futures/turnover")
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 3
    assert len(payload["items"]) == 3
    assert payload["items"][0]["trade_date"] == "2018-11-01"
    assert payload["items"][0]["unit"] == "万亿元"


def test_list_date_range(client):
    response = client.get(
        "/api/v1/futures/turnover", params={"start": "2018-11-02", "end": "2018-11-05"}
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 2
    assert [item["trade_date"] for item in payload["items"]] == ["2018-11-02", "2018-11-05"]


def test_list_pagination(client):
    response = client.get("/api/v1/futures/turnover", params={"limit": 2, "offset": 1})
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 3
    assert len(payload["items"]) == 2
    assert [item["trade_date"] for item in payload["items"]] == ["2018-11-02", "2018-11-05"]


def test_get_single_200(client):
    response = client.get("/api/v1/futures/turnover/2018-11-01")
    assert response.status_code == 200
    payload = response.json()
    assert payload["trade_date"] == "2018-11-01"
    assert payload["unit"] == "万亿元"


def test_get_single_404(client):
    response = client.get("/api/v1/futures/turnover/1999-01-01")
    assert response.status_code == 404
    payload = response.json()
    assert payload["code"] == "FUTURES_TURNOVER_NOT_FOUND"


def test_invalid_start_4xx(client):
    response = client.get("/api/v1/futures/turnover", params={"start": "not-a-date"})
    assert response.status_code == 400


def test_invalid_trade_date_4xx(client):
    response = client.get("/api/v1/futures/turnover/not-a-date")
    assert response.status_code == 400


def test_invalid_limit_4xx(client):
    response = client.get("/api/v1/futures/turnover", params={"limit": 0})
    assert response.status_code == 400


def test_existing_routers_unaffected():
    from app.api import futures_router, market_router, news_router

    market_paths = {route.path for route in market_router.routes}
    news_paths = {route.path for route in news_router.routes}

    # 原有市场 / 资讯路由仍完整
    assert "/api/v1/market/assets" in market_paths
    assert "/api/v1/market/series/{name}" in market_paths
    assert "/api/v1/news" in news_paths
    assert "/api/v1/news/{news_id}" in news_paths
    assert "/api/v1/summaries" in news_paths
    assert "/api/v1/sentiment/series" in news_paths

    # 新增期货路由存在
    futures_paths = {route.path for route in futures_router.routes}
    assert "/api/v1/futures/turnover" in futures_paths
    assert "/api/v1/futures/turnover/{trade_date}" in futures_paths
