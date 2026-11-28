"""TwitterRepository 的单元测试（全部使用临时 SQLite，不接触 news.db）。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.twitter_repository import TwitterRepository


def _row(tweet_id="2074353502105780407", text="hello", **overrides):
    row = {
        "id": "1",
        "tweet_id": tweet_id,
        "twitter_user_id": "1745106082790318080",
        "user_name": "testuser",
        "author_display_name": "Test User",
        "url": f"https://x.com/testuser/status/{tweet_id}",
        "text": text,
        "tweet_type": "post",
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
        "created_at_twitter": "2026/7/7 12:43:09",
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
def repo(tmp_path):
    repository = TwitterRepository(tmp_path / "tw.db")
    repository.init_schema()
    return repository


def _count(repo):
    with repo._connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM twitter_posts").fetchone()[0]


# ------------------------------------------------------------------ #
# 建表 / 字段清洗
# ------------------------------------------------------------------ #
def test_init_schema(tmp_path):
    repository = TwitterRepository(tmp_path / "tw2.db")
    repository.init_schema()
    with repository._connect() as conn:
        names = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "twitter_posts" in names


def test_long_id_kept_as_text():
    tid = "2074353502105780407"
    repo = TwitterRepository(":memory:")
    record, _ = repo._clean_row(_row(tweet_id=tid))
    assert record["tweet_id"] == tid
    assert isinstance(record["tweet_id"], str)
    assert record["twitter_user_id"] == "1745106082790318080"


def test_normalize_datetime():
    assert TwitterRepository._normalize_datetime("2026/7/7 12:43:09") == ("2026-07-07 12:43:09", True)
    assert TwitterRepository._normalize_datetime(None) == (None, True)
    assert TwitterRepository._normalize_datetime("bad") == (None, False)


def test_datetime_no_timezone():
    value, _ = TwitterRepository._normalize_datetime("2026/7/7 12:43:09")
    assert value == "2026-07-07 12:43:09"
    assert "Z" not in value and "+" not in value


def test_normalize_count():
    assert TwitterRepository._normalize_count("65") == (65, "numeric")
    assert TwitterRepository._normalize_count("3.0") == (3, "numeric")


def test_negative_count():
    assert TwitterRepository._normalize_count("-1") == (None, "negative")


def test_invalid_count():
    assert TwitterRepository._normalize_count("abc") == (None, "invalid")
    assert TwitterRepository._normalize_count(None) == (None, "empty")


def test_normalize_bool():
    assert TwitterRepository._normalize_bool("1") == (1, "numeric")
    assert TwitterRepository._normalize_bool("0") == (0, "numeric")


def test_nonstandard_bool():
    assert TwitterRepository._normalize_bool("true") == (None, "invalid")


def test_quoted_json_parse():
    assert TwitterRepository._extract_quoted_tweet_id(
        '{"id":"123","username":"x","author_id":"y","url":"u","text":"t"}'
    ) == ("123", "parsed")


def test_quoted_json_fail_keep_raw():
    repo = TwitterRepository(":memory:")
    record, stats = repo._clean_row(_row(quoted_tweet_raw="{invalid json"))
    assert record["quoted_tweet_raw"] == "{invalid json"
    assert record["quoted_tweet_id"] is None
    assert stats["quoted"] == "fail"


def test_quoted_empty():
    assert TwitterRepository._extract_quoted_tweet_id(None) == (None, "empty")
    assert TwitterRepository._extract_quoted_tweet_id("") == (None, "empty")


def test_text_numeric_kept_as_text():
    repo = TwitterRepository(":memory:")
    record, _ = repo._clean_row(_row(text="2."))
    assert record["text"] == "2."
    assert isinstance(record["text"], str)


# ------------------------------------------------------------------ #
# 导入
# ------------------------------------------------------------------ #
def test_same_text_different_tweet_id(repo):
    rows = [_row(tweet_id="111", text="same text"), _row(tweet_id="222", text="same text")]
    stats = repo.import_rows(rows)
    assert stats["inserted"] == 2
    assert _count(repo) == 2


def test_duplicate_tweet_id_no_double(repo):
    rows = [_row(tweet_id="111"), _row(tweet_id="111", text="updated")]
    stats = repo.import_rows(rows)
    assert stats["csv_duplicate_tweet_id"] == 1
    assert _count(repo) == 1


def test_reimport_update_no_stale(repo):
    repo.import_rows([_row(tweet_id="111", like_count="3")])
    stats = repo.import_rows([_row(tweet_id="111", like_count="99")])
    assert stats["inserted"] == 0
    assert stats["updated"] == 1
    record = repo.get_by_tweet_id("111")
    assert record["like_count"] == 99


def test_transaction_rollback(repo):
    with pytest.raises(sqlite3.IntegrityError):
        with repo._connect() as conn:
            conn.execute(
                "INSERT INTO twitter_posts (tweet_id, text) VALUES ('a', 'x')"
            )
            conn.execute(
                "INSERT INTO twitter_posts (tweet_id, text) VALUES ('a', 'y')"
            )
    assert _count(repo) == 0


def test_news_db_guard():
    from app.scripts.import_twitter import _is_news_index_db

    assert _is_news_index_db(Path("data/.news-index/news.db")) is True
    assert _is_news_index_db(Path("data/other/news.db")) is False


def test_schema_has_all_33_columns(repo):
    """SQLite 表应包含 32 个原始字段对应的列 + 新增 quoted_tweet_id，共 33 列。"""
    with repo._connect() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(twitter_posts)")}
    expected = {
        "source_row_id", "tweet_id", "twitter_user_id", "user_name", "author_display_name",
        "url", "text", "tweet_type", "lang", "source", "origin",
        "is_reply", "is_retweet", "is_quote",
        "conversation_id", "in_reply_to_tweet_id", "in_reply_to_user_id",
        "retweeted_tweet_raw", "quoted_tweet_raw", "quoted_tweet_id",
        "created_at_twitter", "first_collected_at", "last_snapshot_at", "created_at", "updated_at",
        "like_count", "reply_count", "retweet_count", "quote_count", "view_count", "bookmark_count",
        "history_job_id", "last_snapshot_job_id",
    }
    assert cols == expected


def test_all_32_original_fields_roundtrip(repo):
    """全部 32 个原始字段值应正确写入并读回，不因新增 quoted_tweet_id 丢失。"""
    full_row = {
        "id": "12345",
        "tweet_id": "2074353502105780407",
        "twitter_user_id": "1745106082790318080",
        "user_name": "test_user",
        "author_display_name": "Test User",
        "url": "https://x.com/test_user/status/2074353502105780407",
        "text": "完整字段测试正文",
        "tweet_type": "quote",
        "source": "Twitter for iPhone",
        "lang": "zh",
        "is_reply": "1",
        "is_retweet": "0",
        "is_quote": "1",
        "conversation_id": "2074251380370423973",
        "in_reply_to_tweet_id": "2074256982614176131",
        "in_reply_to_user_id": "411840028",
        "retweeted_tweet_raw": "",
        "quoted_tweet_raw": '{"id":"111222333","username":"q","author_id":"9","url":"u","text":"t"}',
        "created_at_twitter": "2026/7/7 12:43:09",
        "like_count": "12",
        "reply_count": "34",
        "retweet_count": "56",
        "quote_count": "78",
        "view_count": "91011",
        "bookmark_count": "1213",
        "origin": "history",
        "history_job_id": "1",
        "first_collected_at": "2026/7/7 15:13:02",
        "last_snapshot_at": "2026/7/17 17:00:00",
        "last_snapshot_job_id": "173",
        "created_at": "2026/7/7 15:13:02",
        "updated_at": "2026/7/17 17:11:28",
    }
    repo.import_rows([full_row])
    record = repo.get_by_tweet_id("2074353502105780407")
    assert record is not None
    # 32 个原始字段逐一核对（id → source_row_id）
    assert record["source_row_id"] == 12345
    assert record["tweet_id"] == "2074353502105780407"
    assert record["twitter_user_id"] == "1745106082790318080"
    assert record["user_name"] == "test_user"
    assert record["author_display_name"] == "Test User"
    assert record["url"] == "https://x.com/test_user/status/2074353502105780407"
    assert record["text"] == "完整字段测试正文"
    assert record["tweet_type"] == "quote"
    assert record["source"] == "Twitter for iPhone"
    assert record["lang"] == "zh"
    assert record["is_reply"] == 1
    assert record["is_retweet"] == 0
    assert record["is_quote"] == 1
    assert record["conversation_id"] == "2074251380370423973"
    assert record["in_reply_to_tweet_id"] == "2074256982614176131"
    assert record["in_reply_to_user_id"] == "411840028"
    assert record["retweeted_tweet_raw"] is None
    assert record["quoted_tweet_raw"] == '{"id":"111222333","username":"q","author_id":"9","url":"u","text":"t"}'
    assert record["quoted_tweet_id"] == "111222333"
    assert record["created_at_twitter"] == "2026-07-07 12:43:09"
    assert record["like_count"] == 12
    assert record["reply_count"] == 34
    assert record["retweet_count"] == 56
    assert record["quote_count"] == 78
    assert record["view_count"] == 91011
    assert record["bookmark_count"] == 1213
    assert record["origin"] == "history"
    assert record["history_job_id"] == "1"
    assert record["first_collected_at"] == "2026-07-07 15:13:02"
    assert record["last_snapshot_at"] == "2026-07-17 17:00:00"
    assert record["last_snapshot_job_id"] == "173"
    assert record["created_at"] == "2026-07-07 15:13:02"
    assert record["updated_at"] == "2026-07-17 17:11:28"


# ------------------------------------------------------------------ #
# count / check_integrity
# ------------------------------------------------------------------ #
def test_count_empty(repo):
    assert repo.count() == 0


def test_count_after_import(repo):
    repo.import_rows([_row(tweet_id="111"), _row(tweet_id="222")])
    assert repo.count() == 2


def test_check_integrity_clean(repo):
    repo.import_rows([_row(tweet_id="111"), _row(tweet_id="222")])
    integrity = repo.check_integrity()
    assert integrity["total_rows"] == 2
    assert integrity["duplicate_tweet_id"] == 0
    assert integrity["null_tweet_id"] == 0
    assert integrity["null_text"] == 0
    assert integrity["null_created_at_twitter"] == 0


def test_check_integrity_detects_anomalies(repo):
    with repo._connect() as conn:
        conn.execute(
            "INSERT INTO twitter_posts (tweet_id, text, created_at_twitter) "
            "VALUES ('ok', 'hello', '2026-01-01 00:00:00')"
        )
        conn.execute("INSERT INTO twitter_posts (tweet_id, text) VALUES ('bad', '')")
    integrity = repo.check_integrity()
    assert integrity["total_rows"] == 2
    assert integrity["duplicate_tweet_id"] == 0
    assert integrity["null_tweet_id"] == 0
    assert integrity["null_text"] == 1
    assert integrity["null_created_at_twitter"] == 1
