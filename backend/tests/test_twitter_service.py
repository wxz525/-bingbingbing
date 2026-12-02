"""TwitterService 的单元测试（使用临时 SQLite，不接触正式 twitter.db）。"""
from __future__ import annotations

import pytest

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


def _seed_rows():
    return [
        _row("2074353502105780407", "hello world", "2026/1/1 10:00:00", "post"),
        _row("222", "goodbye", "2026/1/2 10:00:00", "quote"),
        _row("333", "hello again", "2026/1/3 10:00:00", "post"),
    ]


@pytest.fixture
def service(tmp_path):
    repository = TwitterRepository(tmp_path / "tw.db")
    repository.init_schema()
    repository.import_rows(_seed_rows())
    return TwitterService(repository)


def test_query_all(service):
    response = service.query_posts(limit=100)
    assert response.total == 3
    assert len(response.items) == 3


def test_query_pagination(service):
    response = service.query_posts(limit=2, offset=1)
    assert response.total == 3
    assert len(response.items) == 2
    assert response.limit == 2
    assert response.offset == 1


def test_query_time_range(service):
    # end 边界：end=2026-01-02 应包含当天 10:00:00 的记录
    response = service.query_posts(start="2026-01-02", end="2026-01-02")
    assert response.total == 1
    assert response.items[0].tweet_id == "222"


def test_query_keyword(service):
    response = service.query_posts(keyword="hello", limit=100)
    assert response.total == 2
    assert all("hello" in item.text for item in response.items)


def test_query_type(service):
    response = service.query_posts(tweet_type="post", limit=100)
    assert response.total == 2
    assert all(item.tweet_type == "post" for item in response.items)


def test_query_empty(service):
    response = service.query_posts(keyword="nonexistent", limit=100)
    assert response.total == 0
    assert response.items == []


def test_tweet_id_string_precision(service):
    response = service.query_posts(limit=100)
    ids = [item.tweet_id for item in response.items]
    assert "2074353502105780407" in ids
    assert all(isinstance(i, str) for i in ids)


def test_text_and_time_preserved(service):
    response = service.query_posts(tweet_type="quote", limit=100)
    item = response.items[0]
    assert item.text == "goodbye"
    assert item.created_at_twitter == "2026-01-02 10:00:00"
