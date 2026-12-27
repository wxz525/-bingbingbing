"""新闻时间字段、可用时间与 as_of 历史口径的回归测试。

用小型构造数据（不读取 1.9GB 真实 CSV），覆盖：
秒级发布时间保留、采集时间单独保存、只有日期的保守规则、
as_of 边界（<= 可用、晚 1 秒排除）、聚合前过滤、迁移兼容、重复导入不重复。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from app.news_repository import NEWS_SCHEMA_VERSION, NewsIndexRepository
from app.time_utils import utc_iso, date_only_available, BEIJING


def _row(
    news_id: str,
    title: str,
    published_ts: str,
    collected_ts: str,
    raw_date: str,
) -> list[str]:
    return [
        news_id,
        title,
        "<p>正文</p>",
        "财联社",
        "0",
        "",
        "[]",
        published_ts,
        collected_ts,
        raw_date,
        "1",
    ]


@pytest.fixture()
def news_db(tmp_path: Path) -> tuple[NewsIndexRepository, Path]:
    csv_path = tmp_path / "news.csv"
    rows = [
        # 发布时间 16:37:56（北京），与原始日期一致
        _row("1", "盘后新闻", "1693471076", "1693471094", "2023-08-31"),
        # 早上发布，用于验证“<= as_of 可用”
        _row("2", "早盘新闻", "1693461600", "1693461600", "2023-08-31"),
        # 采集时间早于发布时间：只记录异常，不交换字段
        _row("3", "采集异常", "1693471076", "1693470000", "2023-08-31"),
        # 只有日期、没有可靠发布时间：按次日零点保守推定
        _row("4", "只有日期", "", "", "2023-08-30"),
        # 原始日期与发布时间折算日期不一致：记录异常，日期以发布时间为准
        _row("5", "日期不一致", "1693471076", "1693471094", "2023-09-01"),
        # 毫秒精度发布时间：用于验证同一秒内的文本比较
        _row("6", "毫秒发布", "1715324400500", "", "2024-05-10"),
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        import csv as csv_module

        writer = csv_module.writer(handle)
        for row in rows:
            writer.writerow(row)
    repository = NewsIndexRepository(csv_path, tmp_path / "news.db")
    repository.build()
    return repository, tmp_path / "news.db"


def test_schema_version_and_seconds_kept(news_db: tuple[NewsIndexRepository, Path]) -> None:
    repository, _ = news_db
    detail = repository.get_news("1")
    assert detail is not None
    assert detail["published_at"] == "2023-08-31T08:37:56.000Z"
    assert detail["available_at"] == "2023-08-31T08:37:56.000Z"
    assert detail["time_precision"] == "second"
    assert detail["availability_basis"] == "published_time"
    # 采集时间单独保存，不与发布时间混用
    assert detail["source_collected_at"] == "2023-08-31T08:38:14.000Z"
    assert detail["ingested_at"]

    meta = repository.meta()
    assert meta["status"] == "ready"
    assert meta["precision_counts"].get("second", 0) >= 3


def test_date_only_row_uses_conservative_availability(
    news_db: tuple[NewsIndexRepository, Path],
) -> None:
    repository, _ = news_db
    detail = repository.get_news("4")
    assert detail is not None
    assert detail["published_at"] is None
    assert detail["time_precision"] == "date"
    assert detail["availability_basis"] == "date_conservative"
    expected = utc_iso(date_only_available(date(2023, 8, 30), BEIJING))
    assert detail["available_at"] == expected


def test_quality_stats_flag_anomalies(news_db: tuple[NewsIndexRepository, Path]) -> None:
    repository, _ = news_db
    quality = repository.status_snapshot()["quality"]
    assert quality["collected_before_published"] == 1
    assert quality["date_mismatch"] == 1
    assert quality["estimated_available"] >= 1


def test_list_news_as_of_boundary(news_db: tuple[NewsIndexRepository, Path]) -> None:
    repository, _ = news_db
    # 北京时间 15:00 收盘：16:37 的新闻不可用
    before_close, _ = repository.list_news(
        None, None, None, [], None, None, 1, 50, "2023-08-31T07:00:00.000Z"
    )
    ids_before = {item["id"] for item in before_close}
    assert "1" not in ids_before
    assert "2" in ids_before

    # as_of 恰好等于可用时间：按 <= 规则允许
    exact, _ = repository.list_news(
        None, None, None, [], None, None, 1, 50, "2023-08-31T08:37:56.000Z"
    )
    assert "1" in {item["id"] for item in exact}

    # 晚一秒：必须排除
    one_second_before, _ = repository.list_news(
        None, None, None, [], None, None, 1, 50, "2023-08-31T08:37:55.000Z"
    )
    assert "1" not in {item["id"] for item in one_second_before}


def test_millisecond_precision_boundary(news_db: tuple[NewsIndexRepository, Path]) -> None:
    """同一秒内：500ms 的新闻在 000ms 的 as_of 下不可用。"""
    repository, _ = news_db
    detail = repository.get_news("6")
    assert detail is not None
    assert detail["published_at"] == "2024-05-10T07:00:00.500Z"
    assert detail["time_precision"] == "millisecond"

    not_yet, _ = repository.list_news(
        None, None, None, [], None, None, 1, 50, "2024-05-10T07:00:00.000Z"
    )
    assert "6" not in {item["id"] for item in not_yet}

    exactly, _ = repository.list_news(
        None, None, None, [], None, None, 1, 50, "2024-05-10T07:00:00.500Z"
    )
    assert "6" in {item["id"] for item in exactly}


def test_sentiment_series_filters_before_grouping(
    news_db: tuple[NewsIndexRepository, Path],
) -> None:
    repository, _ = news_db
    # 不加 as_of：当天两条都算
    full = repository.sentiment_series("", None, None, "day")
    assert full
    # 收盘时点：只有早盘新闻计入
    cutoff = repository.sentiment_series("", None, None, "day", "2023-08-31T07:00:00.000Z")
    total_full = sum(point["total"] for point in full)
    total_cut = sum(point["total"] for point in cutoff)
    assert total_cut < total_full


def test_rebuild_is_idempotent(news_db: tuple[NewsIndexRepository, Path]) -> None:
    repository, db_path = news_db
    before = repository.meta()["total"]
    repository.build()
    after = repository.meta()["total"]
    assert before == after == 6


def test_legacy_database_is_migrated_in_place(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    with sqlite3.connect(db_path) as connection:
        connection.executescript(
            """
            CREATE TABLE news (
                news_id TEXT PRIMARY KEY,
                trade_date TEXT NOT NULL,
                title TEXT NOT NULL,
                source TEXT,
                stocks TEXT,
                content BLOB,
                topics TEXT,
                market_level TEXT,
                sentiment TEXT
            );
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            """
        )
        connection.execute(
            "INSERT INTO news (news_id, trade_date, title, source, stocks, topics) "
            "VALUES ('legacy-1', '2023-08-31', '旧库新闻', '财联社', '[]', '')"
        )
        connection.execute("INSERT INTO meta (key, value) VALUES ('row_count', '1')")
        connection.commit()

    repository = NewsIndexRepository(tmp_path / "missing.csv", db_path)
    assert repository.status_snapshot()["status"] == "ready"
    detail = repository.get_news("legacy-1")
    assert detail is not None
    # 旧库没有原始发布时间：不把 trade_date 推定成严格可用时间
    assert detail["published_at"] is None
    assert detail["time_precision"] == "date"
    assert detail["availability_basis"] == "legacy_trade_date_unknown"
    assert detail["available_at"] is None
    # 旧记录在严格历史口径下必须被排除
    rows, total = repository.list_news(
        None, None, None, [], None, None, 1, 10, "2024-01-01T00:00:00.000Z"
    )
    assert total == 0 and rows == []
    # 但普通浏览仍然可用
    browsing, browsing_total = repository.list_news(None, None, None, [], None, None, 1, 10)
    assert browsing_total == 1 and browsing[0]["id"] == "legacy-1"

    with sqlite3.connect(db_path) as connection:
        meta = dict(connection.execute("SELECT key, value FROM meta").fetchall())
    assert meta["schema_version"] == str(NEWS_SCHEMA_VERSION)

    # 重复迁移不产生重复记录
    again = repository.migrate_existing()
    browsing_again, total_again = repository.list_news(None, None, None, [], None, None, 1, 10)
    assert total_again == 1 and again["added_columns"] == 0
