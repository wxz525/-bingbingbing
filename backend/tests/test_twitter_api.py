"""Twitter API 的测试（使用 TestClient 与临时 SQLite，不接触正式库）。"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import twitter_router
from app.errors import register_exception_handlers
from app.twitter_repository import TwitterRepository
from app.twitter_service import TwitterService


def _row(tweet_id, text, created_at_twitter="2026/1/1 10:00:00", tweet_type="post", **overrides):
    row = {
        "id": "1",
        "tweet_id": tweet_id,
        "twitter_user_id": "1745106082790318080",
        "user_name": "testuser",
        "author_display_name": "Test User",
        "url": f"https://x.com/testuser/status/{tweet_id}",
        "text": text,
        "tweet_type": tweet_type,
        "source": "Twitter for iPhone",
        "lang": "en",
        "is_reply": "0",
        "is_retweet": "0",
        "is_quote": "0",
        "conversation_id": "2074251380370423973",
        "in_reply_to_tweet_id": "",
        "in_reply_to_user_id": "",
        "retweeted_tweet_raw": "",
        "quoted_tweet_raw": "",
        "created_at_twitter": created_at_twitter,
        "like_count": "3",
        "reply_count": "4",
        "retweet_count": "0",
        "quote_count": "0",
        "view_count": "2385",
        "bookmark_count": "2",
        "origin": "history",
        "history_job_id": "1",
        "first_collected_at": "2026/7/7 15:13:02",
        "last_snapshot_at": "",
        "last_snapshot_job_id": "",
        "created_at": "2026/7/7 15:13:02",
        "updated_at": "2026/7/7 15:13:02",
    }
    row.update(overrides)
    return row


@pytest.fixture
def client(tmp_path):
    repository = TwitterRepository(tmp_path / "tw.db")
    repository.init_schema()
    repository.import_rows(
        [
            _row("2074353502105780407", "hello world", "2026/1/1 10:00:00", "post"),
            _row("222", "goodbye", "2026/1/2 10:00:00", "quote"),
            _row("333", "hello again", "2026/1/3 10:00:00", "post"),
        ]
    )
    app = FastAPI()
    app.state.twitter_service = TwitterService(repository)
    app.include_router(twitter_router)
    register_exception_handlers(app)
    return TestClient(app)


def test_posts_200(client):
    response = client.get("/api/v1/twitter/posts")
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 3
    assert len(payload["items"]) == 3


def test_pagination(client):
    response = client.get("/api/v1/twitter/posts", params={"limit": 2, "offset": 1})
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 3
    assert len(payload["items"]) == 2


def test_time_range(client):
    response = client.get("/api/v1/twitter/posts", params={"start": "2026-01-02", "end": "2026-01-02"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 1
    assert payload["items"][0]["tweet_id"] == "222"


def test_keyword(client):
    response = client.get("/api/v1/twitter/posts", params={"keyword": "hello"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 2


def test_type(client):
    response = client.get("/api/v1/twitter/posts", params={"tweet_type": "post"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 2


def test_empty(client):
    response = client.get("/api/v1/twitter/posts", params={"keyword": "nonexistent"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 0
    assert payload["items"] == []


def test_tweet_id_string(client):
    response = client.get("/api/v1/twitter/posts")
    payload = response.json()
    ids = [item["tweet_id"] for item in payload["items"]]
    assert "2074353502105780407" in ids
    assert all(isinstance(i, str) for i in ids)


def test_invalid_date_4xx(client):
    response = client.get("/api/v1/twitter/posts", params={"start": "not-a-date"})
    assert response.status_code == 400


def test_start_after_end_400(client):
    response = client.get("/api/v1/twitter/posts", params={"start": "2026-01-03", "end": "2026-01-01"})
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_DATE_RANGE"


def test_invalid_limit_4xx(client):
    response = client.get("/api/v1/twitter/posts", params={"limit": 2000})
    assert response.status_code == 400


def test_invalid_offset_4xx(client):
    response = client.get("/api/v1/twitter/posts", params={"offset": -1})
    assert response.status_code == 400


def test_no_conflict_with_other_routers():
    from app.api import calendar_router, futures_router, indicator_router, market_router, twitter_router

    indicator_paths = {route.path for route in indicator_router.routes}
    assert "/api/v1/economic-indicators/{indicator_id}/series" in indicator_paths

    calendar_paths = {route.path for route in calendar_router.routes}
    assert "/api/v1/economic-calendar/events" in calendar_paths

    market_paths = {route.path for route in market_router.routes}
    assert "/api/v1/market/indicators" in market_paths

    futures_paths = {route.path for route in futures_router.routes}
    assert "/api/v1/futures/turnover" in futures_paths

    twitter_paths = {route.path for route in twitter_router.routes}
    assert "/api/v1/twitter/posts" in twitter_paths
