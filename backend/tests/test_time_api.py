"""as_of 参数严格性与宏观日历时间口径的接口/服务测试。

- 非法 as_of（乱字符串、2024-02-30、空字符串、非法时区）必须 422，绝不退化成全量。
- 合法日期与带时区时间正常放行。
- 计划公布时间已知但实际公布时间未知时，日历实际值不进入严格历史分析。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from test_app_integration import app  # noqa: F401  (复用集成 fixture)

from app.calendar_repository import CalendarRepository
from app.calendar_service import CalendarService

INVALID_AS_OF = ["invalid", "2024-02-30", "", "   ", "2024-05-10 25:00", "2024-05-10T07:00:00+99:00"]


@pytest.fixture
def client(app):  # noqa: F811
    return TestClient(app)


@pytest.mark.parametrize("bad", INVALID_AS_OF)
def test_news_rejects_invalid_as_of(client: TestClient, bad: str) -> None:
    response = client.get("/api/v1/news", params={"as_of": bad})
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "INVALID_AS_OF"


@pytest.mark.parametrize("bad", INVALID_AS_OF)
def test_sentiment_endpoints_reject_invalid_as_of(client: TestClient, bad: str) -> None:
    series = client.get("/api/v1/sentiment/series", params={"topic": "货币政策", "as_of": bad})
    assert series.status_code == 422, series.text
    overview = client.get("/api/v1/sentiment/overview", params={"as_of": bad})
    assert overview.status_code == 422, overview.text


@pytest.mark.parametrize("bad", INVALID_AS_OF)
def test_market_and_summaries_reject_invalid_as_of(client: TestClient, bad: str) -> None:
    market = client.get("/api/v1/market/series/沪深300", params={"as_of": bad})
    assert market.status_code == 422, market.text
    summaries = client.get("/api/v1/summaries", params={"as_of": bad})
    assert summaries.status_code == 422, summaries.text


@pytest.mark.parametrize(
    "good",
    ["2024-05-10", "2024-05-10 15:00:00", "2024-05-10T07:00:00Z", "2024-05-10T15:00:00+08:00"],
)
def test_valid_as_of_is_accepted(client: TestClient, good: str) -> None:
    news = client.get("/api/v1/news", params={"as_of": good})
    assert news.status_code == 200, news.text
    market = client.get("/api/v1/market/series/沪深300", params={"as_of": good})
    assert market.status_code == 200, market.text
    # 收盘前（北京时间 00:00）当天收盘价不可用
    payload = market.json()
    if good.startswith("2024-05-10"):
        assert all(point[0] < "2024-05-10" for point in payload["points"])
        assert payload["as_of"].endswith("Z")


def test_no_as_of_keeps_browsing_behaviour(client: TestClient) -> None:
    news = client.get("/api/v1/news")
    assert news.status_code == 200
    market = client.get("/api/v1/market/series/沪深300")
    assert market.status_code == 200
    assert market.json()["excluded_points"] == 0


def test_calendar_planned_time_does_not_make_fact_available(monkeypatch, tmp_path) -> None:
    repository = CalendarRepository(tmp_path / "calendar.db")
    repository.init_schema()
    repository.import_rows(
        [
            {
                "IndicatorName": "指标A",
                "OccurDate": "2012-01-02 00:00:00",
                "OccurTime": "9:00",
                "HomeCountry": 601,
                "IndicatorFormer": "1.0",
                "IndicatorForecast": "1.1",
                "IndicatorFact": "1.2",
            }
        ]
    )
    fake_settings = SimpleNamespace(
        calendar_source_timezone="Asia/Shanghai",
        calendar_allow_estimated_available=False,
    )
    monkeypatch.setattr("app.calendar_service.get_settings", lambda: fake_settings)
    service = CalendarService(repository)
    item = service.query_events().items[0]

    # 计划时间已知
    assert item.planned_at == "2012-01-02T01:00:00.000Z"
    assert item.planned_at_beijing == "2012-01-02 09:00:00"
    # 实际公布时间未知 → 严格可用时间为空，实际值不可进入严格分析
    assert item.actual_published_at is None
    assert item.available_at is None
    assert item.estimated_available_at is None
    assert item.time_quality == "estimated"
    # 原始字段保持原样，页面仍可展示
    assert item.occur_time == "09:00"
    assert item.indicator_fact == 1.2


def test_calendar_estimated_available_when_enabled(monkeypatch, tmp_path) -> None:
    repository = CalendarRepository(tmp_path / "calendar.db")
    repository.init_schema()
    repository.import_rows(
        [
            {
                "IndicatorName": "指标B",
                "OccurDate": "2012-01-02 00:00:00",
                "OccurTime": "9:00",
                "HomeCountry": 601,
                "IndicatorFact": "1.2",
            }
        ]
    )
    fake_settings = SimpleNamespace(
        calendar_source_timezone="Asia/Shanghai",
        calendar_allow_estimated_available=True,
    )
    monkeypatch.setattr("app.calendar_service.get_settings", lambda: fake_settings)
    item = CalendarService(repository).query_events().items[0]
    # 探索性估算单独给出，严格可用时间仍为空
    assert item.estimated_available_at == "2012-01-02T01:00:00.000Z"
    assert item.available_at is None
