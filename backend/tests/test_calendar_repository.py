"""CalendarRepository 的单元测试（全部使用临时 SQLite，不接触 news.db）。"""
from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

import pytest

from app.calendar_repository import CalendarRepository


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
def repo(tmp_path):
    repository = CalendarRepository(tmp_path / "cal.db")
    repository.init_schema()
    return repository


def _count(repo):
    with repo._connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM event_calendar").fetchone()[0]


def test_init_schema(tmp_path):
    repository = CalendarRepository(tmp_path / "cal2.db")
    repository.init_schema()
    with repository._connect() as conn:
        names = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "event_calendar" in names


def test_normalize_time():
    assert CalendarRepository._normalize_time("6:30") == "06:30"
    assert CalendarRepository._normalize_time("16:13") == "16:13"
    assert CalendarRepository._normalize_time("25:00") is None
    assert CalendarRepository._normalize_time("abc") is None
    assert CalendarRepository._normalize_time(None) is None


def test_parse_value_numeric():
    assert CalendarRepository._parse_value("52.0") == (52.0, "52.0", "numeric")


def test_parse_value_note_extract():
    value, raw, category = CalendarRepository._parse_value("52.0(初值52.1)")
    assert value == 52.0
    assert raw == "52.0(初值52.1)"
    assert category == "note"


def test_parse_value_range():
    value, raw, category = CalendarRepository._parse_value("0-0.1")
    assert value is None and raw == "0-0.1" and category == "range"


def test_parse_value_not_published():
    value, raw, category = CalendarRepository._parse_value("未公布")
    assert value is None and raw == "未公布" and category == "not_published"


def test_parse_value_empty():
    assert CalendarRepository._parse_value(None) == (None, None, "empty")
    assert CalendarRepository._parse_value("") == (None, None, "empty")


def test_parse_value_malformed():
    value, raw, category = CalendarRepository._parse_value("57.999.95")
    assert value is None and raw == "57.999.95" and category == "malformed"


def test_event_id_stable():
    a = CalendarRepository._build_event_id("2012-01-02", 601, "测试指标")
    b = CalendarRepository._build_event_id("2012-01-02", 601, "测试指标")
    assert a == b
    assert a == hashlib.sha1("2012-01-02|601|测试指标".encode("utf-8")).hexdigest()


def test_import_duplicate_no_double(repo):
    rows = [_row(), _row(date="2012-01-03")]
    stats = repo.import_rows(rows)
    assert stats["inserted"] == 2
    assert stats["updated"] == 0
    assert _count(repo) == 2

    stats2 = repo.import_rows(rows)
    assert stats2["inserted"] == 0
    assert stats2["updated"] == 2
    assert _count(repo) == 2


def test_update_no_stale(repo):
    repo.import_rows([_row(fact="52.3")])
    stats = repo.import_rows([_row(fact="53.0")])
    assert stats["inserted"] == 0
    assert stats["updated"] == 1
    assert _count(repo) == 1
    with repo._connect() as conn:
        fact = conn.execute("SELECT indicator_fact FROM event_calendar").fetchone()[0]
    assert fact == 53.0


def test_unique_constraint_enforced(repo):
    with repo._connect() as conn:
        conn.execute(
            "INSERT INTO event_calendar (event_id, occur_date, occur_time, occur_datetime, "
            "indicator_name, home_country) VALUES ('a','2020-01-01','00:00','2020-01-01 00:00','X',601)"
        )
    with pytest.raises(sqlite3.IntegrityError):
        with repo._connect() as conn:
            conn.execute(
                "INSERT INTO event_calendar (event_id, occur_date, occur_time, occur_datetime, "
                "indicator_name, home_country) VALUES ('b','2020-01-01','00:00','2020-01-01 00:00','X',601)"
            )


def test_transaction_rollback(repo):
    with pytest.raises(sqlite3.IntegrityError):
        with repo._connect() as conn:
            conn.execute(
                "INSERT INTO event_calendar (event_id, occur_date, occur_time, occur_datetime, "
                "indicator_name, home_country) VALUES ('a','2020-01-01','00:00','2020-01-01 00:00','X',601)"
            )
            # 相同自然键 → 违反 UNIQUE，事务应整体回滚
            conn.execute(
                "INSERT INTO event_calendar (event_id, occur_date, occur_time, occur_datetime, "
                "indicator_name, home_country) VALUES ('b','2020-01-01','00:00','2020-01-01 00:00','X',601)"
            )
    assert _count(repo) == 0


def test_news_db_guard():
    from app.scripts.import_calendar import _is_news_index_db

    assert _is_news_index_db(Path("data/.news-index/news.db")) is True
    assert _is_news_index_db(Path("data/other/news.db")) is False
    assert _is_news_index_db(Path("data/.news-index/other.db")) is False


# ------------------------------------------------------------------ #
# query_events 查询接口
# ------------------------------------------------------------------ #
def _seed_events(repo):
    repo.import_rows(
        [
            _row(date="2012-01-02", time="9:00", name="指标A", country=601),
            _row(date="2012-01-02", time="10:00", name="指标B", country=601),
            _row(date="2012-01-03", time="8:00", name="指标A", country=602),
            _row(date="2012-01-04", time="9:30", name="指标A", country=601),
        ]
    )


def test_query_events_no_filter(repo):
    _seed_events(repo)
    events = repo.query_events(limit=100)
    assert len(events) == 4


def test_query_events_date_range(repo):
    _seed_events(repo)
    events = repo.query_events(start="2012-01-03", end="2012-01-04", limit=100)
    assert [e["occur_date"] for e in events] == ["2012-01-03", "2012-01-04"]


def test_query_events_country_filter(repo):
    _seed_events(repo)
    events = repo.query_events(home_country=602, limit=100)
    assert len(events) == 1
    assert events[0]["home_country"] == 602


def test_query_events_indicator_filter(repo):
    _seed_events(repo)
    events = repo.query_events(indicator="指标A", limit=100)
    assert len(events) == 3
    assert all(e["indicator_name"] == "指标A" for e in events)


def test_query_events_combined_filter(repo):
    _seed_events(repo)
    events = repo.query_events(
        start="2012-01-02", end="2012-01-03", home_country=601, indicator="指标A", limit=100
    )
    assert len(events) == 1
    assert events[0]["occur_date"] == "2012-01-02"


def test_query_events_pagination_and_sort(repo):
    _seed_events(repo)
    page1 = repo.query_events(limit=2, offset=0)
    page2 = repo.query_events(limit=2, offset=2)
    assert len(page1) == 2
    assert len(page2) == 2
    keys = [(e["occur_date"], e["occur_time"]) for e in page1 + page2]
    assert keys == sorted(keys)
    assert page1[0]["occur_date"] == "2012-01-02"
    assert page1[0]["occur_time"] == "09:00"


def test_query_events_empty_result(repo):
    _seed_events(repo)
    events = repo.query_events(start="2015-01-01", end="2015-12-31", limit=100)
    assert events == []


def test_query_events_raw_values_preserved(repo):
    repo.import_rows(
        [
            _row(
                date="2012-01-02", time="9:00", name="指标C", country=601,
                former="52.0(初值52.1)", forecast="0-0.1", fact="未公布",
            )
        ]
    )
    events = repo.query_events(indicator="指标C", limit=100)
    assert len(events) == 1
    event = events[0]
    assert event["indicator_former"] == 52.0
    assert event["former_raw"] == "52.0(初值52.1)"
    assert event["forecast_raw"] == "0-0.1"
    assert event["fact_raw"] == "未公布"
    assert event["indicator_fact"] is None
