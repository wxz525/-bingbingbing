"""全量集成验收测试：通过真实的 create_app() 验证所有 Service/API 装配与路由。

使用 mock settings 将各数据源路径指向临时目录，避免触碰正式数据库；
新闻索引因 CSV 不存在而安全跳过，不启动后台构建。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


def _twitter_row(tweet_id: str, text: str) -> dict:
    return {
        "tweet_id": tweet_id,
        "text": text,
        "created_at_twitter": "2026/1/1 10:00:00",
    }


@pytest.fixture
def app(tmp_path, monkeypatch):
    from app.calendar_repository import CalendarRepository
    from app.futures_turnover_repository import FuturesTurnoverRepository
    from app.indicator_repository import IndicatorRepository
    from app.twitter_repository import TwitterRepository
    from app.wechat_repository import WechatRepository
    from app.scripts.import_market import import_market
    from test_market_import import write_market_fixture

    market_data_dir = tmp_path / "market_csv"
    write_market_fixture(market_data_dir)
    market_db = tmp_path / "market.db"
    import_market(market_db, market_data_dir)

    futures_db = tmp_path / "futures.db"
    futures_repo = FuturesTurnoverRepository(futures_db)
    futures_repo.init_schema()
    futures_repo.import_rows(
        [
            {"日期": "2018-11-01", "成交额（万亿元）": 0.846019440655},
            {"日期": "2018-11-02", "成交额（万亿元）": 1.01659204334},
        ]
    )

    indicator_db = tmp_path / "indicator.db"
    indicator_repo = IndicatorRepository(indicator_db)
    indicator_repo.init_schema()
    indicator_repo.import_data(
        [
            ("X01", "序列1", "X01-序列1", None, None, None, None, None,
             "unknown", "2023-01-01", "2023-01-02", 2),
        ],
        [
            ("X01", "序列1", "2023-01-01", 1.0),
            ("X01", "序列1", "2023-01-02", 2.0),
        ],
    )

    calendar_db = tmp_path / "calendar.db"
    calendar_repo = CalendarRepository(calendar_db)
    calendar_repo.init_schema()
    calendar_repo.import_rows(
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

    twitter_db = tmp_path / "twitter.db"
    twitter_repo = TwitterRepository(twitter_db)
    twitter_repo.init_schema()
    twitter_repo.import_rows([_twitter_row("111", "hello world")])

    wechat_db = tmp_path / "wechat.db"
    wechat_repo = WechatRepository(wechat_db)
    wechat_repo.init_schema()
    wechat_repo.import_rows(
        [
            {
                "链接": "https://example.com/a",
                "日期": "2024-01-01",
                "文章标题": "文章A",
                "相关方": "主体甲",
            }
        ]
    )

    from app.scripts.import_reports import import_reports
    from test_reports_import import write_report

    reports_data_dir = tmp_path / "reports"
    write_report(reports_data_dir, "2024-05-01-机构A-标题一.md", "研报正文一")
    reports_db = tmp_path / "reports.db"
    import_reports(reports_db, reports_data_dir)

    settings = SimpleNamespace(
        market_db_path=market_db,
        news_csv_path=tmp_path / "news" / "news.csv",
        news_index_path=tmp_path / "news" / "news.db",
        reports_db_path=reports_db,
        futures_db_path=futures_db,
        indicator_db_path=indicator_db,
        calendar_db_path=calendar_db,
        annotation_db_path=tmp_path / "annotation.db",
        twitter_db_path=twitter_db,
        wechat_db_path=wechat_db,
        state_db_path=tmp_path / "state.db",
        # 集成测试不启动流水线后台线程，任务由用例显式驱动
        pipeline_enabled=False,
        cors_origins=["http://localhost:5173"],
    )
    monkeypatch.setattr("app.main.get_settings", lambda: settings)
    return create_app()


@pytest.fixture
def client(app):
    return TestClient(app)


def test_all_routers_registered(app):
    paths = set(app.openapi()["paths"].keys())
    expected = {
        "/api/v1/market/assets",
        "/api/v1/market/series/{name}",
        "/api/v1/news",
        "/api/v1/news/{news_id}",
        "/api/v1/futures/turnover",
        "/api/v1/futures/turnover/{trade_date}",
        "/api/v1/economic-indicators",
        "/api/v1/economic-indicators/{indicator_id}/series",
        "/api/v1/economic-calendar/events",
        "/api/v1/twitter/posts",
        "/api/v1/wechat/articles",
        "/api/v1/pipeline/tasks",
        "/api/v1/pipeline/state/latest",
        "/api/v1/pipeline/alerts",
    }
    for path in expected:
        assert path in paths, f"缺少路由: {path}"


def test_services_in_state(app):
    for name in (
        "market_service",
        "news_service",
        "futures_service",
        "indicator_service",
        "calendar_service",
        "twitter_service",
        "wechat_service",
    ):
        assert getattr(app.state, name) is not None, f"缺少 Service: {name}"


def test_futures_chain(client):
    response = client.get("/api/v1/futures/turnover")
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 2
    assert payload["items"][0]["unit"] == "万亿元"


def test_indicator_chain(client):
    response = client.get("/api/v1/economic-indicators")
    assert response.status_code == 200
    assert response.json()["total"] == 1

    series = client.get("/api/v1/economic-indicators/1/series")
    assert series.status_code == 200
    assert series.json()["total"] == 2


def test_calendar_chain(client):
    response = client.get("/api/v1/economic-calendar/events")
    assert response.status_code == 200
    assert response.json()["total"] == 1


def test_twitter_chain(client):
    response = client.get("/api/v1/twitter/posts")
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 1
    assert payload["items"][0]["tweet_id"] == "111"


def test_wechat_chain(client):
    response = client.get("/api/v1/wechat/articles")
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 1
    assert payload["items"][0]["url"] == "https://example.com/a"


def test_market_news_routes_unchanged(app):
    paths = set(app.openapi()["paths"].keys())
    assert "/api/v1/market/indicators" in paths
    assert "/api/v1/market/indicators/{key}" in paths
    assert "/api/v1/news" in paths
    assert "/api/v1/summaries" in paths
    assert "/api/v1/sentiment/series" in paths


def test_independent_db_paths(app):
    paths = {
        app.state.futures_service._repository._db_path,
        app.state.indicator_service._repository._db_path,
        app.state.calendar_service._repository._db_path,
        app.state.twitter_service._repository._db_path,
        app.state.wechat_service._repository._db_path,
    }
    assert len(paths) == 5


def test_health_endpoint(client):
    response = client.get("/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["uptime_seconds"] >= 0


def test_auth_me_when_auth_disabled(client):
    response = client.get("/api/v1/auth/me")
    assert response.status_code == 200
    assert response.json()["username"] == "anonymous"
    assert response.json()["auth_enabled"] is False


def test_admin_status_when_auth_disabled(client):
    response = client.get("/api/v1/admin/status")
    assert response.status_code == 200
    payload = response.json()
    assert payload["auth_enabled"] is False
    names = {item["name"] for item in payload["datasets"]}
    assert {"market", "futures", "indicator", "calendar", "twitter", "wechat"} <= names


def test_openapi_documents_error_contract(app):
    schema = app.openapi()
    assert "ErrorResponse" in schema["components"]["schemas"]
    assert "HTTPBearer" in schema["components"]["securitySchemes"]
    responses = schema["paths"]["/api/v1/market/series/{name}"]["get"]["responses"]
    for status_code in ("400", "401", "403", "404", "429", "500"):
        assert status_code in responses, f"OpenAPI 缺少错误响应文档: {status_code}"
    assert "200" in schema["paths"]["/api/v1/auth/token"]["post"]["responses"]


def test_error_envelope_shape_404(client):
    response = client.get("/api/v1/market/series/不存在的标的")
    assert response.status_code == 404
    payload = response.json()
    assert set(payload) == {"code", "message", "field_errors"}
    assert payload["code"] == "MARKET_ASSET_NOT_FOUND"
