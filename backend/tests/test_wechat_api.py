"""Wechat API 的测试（使用 TestClient 与临时 SQLite，不接触正式库）。"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import wechat_router
from app.errors import register_exception_handlers
from app.wechat_repository import WechatRepository
from app.wechat_service import WechatService


def _row(url, date="2024-01-01", title="测试文章", related_party="测试主体"):
    return {
        "链接": url,
        "日期": date,
        "文章标题": title,
        "相关方": related_party,
    }


@pytest.fixture
def client(tmp_path):
    repository = WechatRepository(tmp_path / "wechat.db")
    repository.init_schema()
    repository.import_rows(
        [
            _row("https://example.com/a", "2024-01-01", "文章A", "主体甲"),
            _row("https://example.com/b", "2024-01-02", "文章B", "主体乙"),
            _row("https://example.com/c", "2024-01-03", "文章C标题", "主体甲"),
        ]
    )
    app = FastAPI()
    app.state.wechat_service = WechatService(repository)
    app.include_router(wechat_router)
    register_exception_handlers(app)
    return TestClient(app)


def test_articles_200(client):
    response = client.get("/api/v1/wechat/articles")
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 3
    assert len(payload["items"]) == 3


def test_pagination(client):
    response = client.get("/api/v1/wechat/articles", params={"limit": 2, "offset": 1})
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 3
    assert len(payload["items"]) == 2


def test_date_range(client):
    response = client.get(
        "/api/v1/wechat/articles", params={"start": "2024-01-02", "end": "2024-01-03"}
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 2


def test_title_keyword(client):
    response = client.get("/api/v1/wechat/articles", params={"title": "标题"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 1
    assert payload["items"][0]["title"] == "文章C标题"


def test_related_party(client):
    response = client.get("/api/v1/wechat/articles", params={"related_party": "主体甲"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 2


def test_empty(client):
    response = client.get("/api/v1/wechat/articles", params={"title": "不存在"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 0
    assert payload["items"] == []


def test_url_preserved(client):
    response = client.get("/api/v1/wechat/articles", params={"related_party": "主体乙"})
    payload = response.json()
    assert payload["items"][0]["url"] == "https://example.com/b"


def test_invalid_date_4xx(client):
    response = client.get("/api/v1/wechat/articles", params={"start": "not-a-date"})
    assert response.status_code == 400


def test_start_after_end_400(client):
    response = client.get("/api/v1/wechat/articles", params={"start": "2024-01-03", "end": "2024-01-01"})
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_DATE_RANGE"


def test_invalid_limit_4xx(client):
    response = client.get("/api/v1/wechat/articles", params={"limit": 2000})
    assert response.status_code == 400


def test_invalid_offset_4xx(client):
    response = client.get("/api/v1/wechat/articles", params={"offset": -1})
    assert response.status_code == 400


def test_no_conflict_with_other_routers():
    from app.api import (
        calendar_router,
        futures_router,
        indicator_router,
        market_router,
        twitter_router,
        wechat_router,
    )

    assert "/api/v1/economic-indicators/{indicator_id}/series" in {
        route.path for route in indicator_router.routes
    }
    assert "/api/v1/economic-calendar/events" in {route.path for route in calendar_router.routes}
    assert "/api/v1/twitter/posts" in {route.path for route in twitter_router.routes}
    assert "/api/v1/market/indicators" in {route.path for route in market_router.routes}
    assert "/api/v1/futures/turnover" in {route.path for route in futures_router.routes}
    assert "/api/v1/wechat/articles" in {route.path for route in wechat_router.routes}
