"""内部标注工具隔离：默认关闭、权限拒绝、关闭后数据不丢失。"""
from __future__ import annotations

import sqlite3
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.annotation.repository import AnnotationRepository
from app.annotation.service import AnnotationService
from app.api import annotation_router
from app.calendar_repository import CalendarRepository
from app.errors import register_exception_handlers
from app.main import create_app
from app.security import AuthUser, create_access_token


def _row(date, name, country=601, fact="3.5", forecast="3.0"):
    return {
        "IndicatorName": name,
        "OccurDate": f"{date} 00:00:00",
        "OccurTime": "09:00",
        "HomeCountry": country,
        "IndicatorFormer": "3.0",
        "IndicatorForecast": forecast,
        "IndicatorFact": fact,
    }


LABEL = {
    "event_type": "economic_data",
    "sentiment": "negative",
    "macro_meaning": ["inflation_up"],
    "asset_directions": {"equity": {"direction": "negative", "score": -1}},
    "horizon": "short",
    "importance": "high",
    "confidence": "medium",
    "rationale": "CPI 高于预期，通胀上行推升紧缩预期",
}


def _build_app(tmp_path, *, enabled: bool, users: dict[str, AuthUser] | None = None) -> FastAPI:
    cal = CalendarRepository(tmp_path / "cal.db")
    cal.init_schema()
    cal.import_rows([_row("2024-01-02", "中国12月CPI数据")])
    repo = AnnotationRepository(tmp_path / "ann.db")
    repo.init_schema()

    application = FastAPI()
    register_exception_handlers(application)
    application.state.settings = SimpleNamespace(
        auth_enabled=True,
        internal_annotation_enabled=enabled,
        jwt_secret="test-secret",
        jwt_algorithm="HS256",
        jwt_issuer="fund-archive-api",
    )
    application.state.auth_users = users or {}
    application.state.annotation_service = AnnotationService(repo, cal)
    application.include_router(annotation_router)
    return application


def _token(app, username):
    token, _ = create_access_token(
        app.state.auth_users[username], secret="test-secret", algorithm="HS256",
        issuer="fund-archive-api", expire_minutes=30,
    )
    return {"Authorization": f"Bearer {token}"}


USERS = {
    "alice": AuthUser(username="alice", roles=("analyst",)),
    "carol": AuthUser(username="carol", roles=("admin",)),
    "vic": AuthUser(username="vic", roles=("viewer",)),
}


# ------------------------------------------------------------------ 默认关闭
@pytest.mark.parametrize(
    "method,path",
    [
        ("get", "/api/v1/macro-annotation/spec"),
        ("get", "/api/v1/macro-annotation/events"),
        ("get", "/api/v1/macro-annotation/stats"),
        ("get", "/api/v1/macro-annotation/agreement"),
        ("get", "/api/v1/macro-annotation/export"),
        ("post", "/api/v1/macro-annotation/models/train"),
        ("put", "/api/v1/macro-annotation/events/x/annotation"),
    ],
)
def test_disabled_feature_rejects_all_paths(tmp_path, method, path):
    app = _build_app(tmp_path, enabled=False, users=USERS)
    client = TestClient(app)
    headers = _token(app, "carol")
    response = getattr(client, method)(path, headers=headers)
    assert response.status_code == 404
    assert response.json()["code"] == "INTERNAL_FEATURE_DISABLED"


def test_disabled_feature_hides_existence_without_token(tmp_path):
    """未授权且功能关闭时同样只返回 404，不泄露“需要登录”。"""
    client = TestClient(_build_app(tmp_path, enabled=False, users=USERS))
    response = client.get("/api/v1/macro-annotation/events")
    assert response.status_code == 404
    assert response.json()["code"] == "INTERNAL_FEATURE_DISABLED"


def test_customer_app_does_not_register_annotation_routes(tmp_path, monkeypatch):
    """客户版（默认配置）OpenAPI 中不应出现任何标注接口。"""
    cal = CalendarRepository(tmp_path / "cal.db")
    cal.init_schema()
    repo = AnnotationRepository(tmp_path / "ann.db")
    repo.init_schema()
    settings = SimpleNamespace(
        market_db_path=tmp_path / "market.db",
        news_csv_path=tmp_path / "news.csv",
        news_index_path=tmp_path / "news.db",
        reports_db_path=tmp_path / "reports.db",
        futures_db_path=tmp_path / "futures.db",
        indicator_db_path=tmp_path / "indicator.db",
        calendar_db_path=tmp_path / "cal.db",
        annotation_db_path=tmp_path / "ann.db",
        twitter_db_path=tmp_path / "twitter.db",
        wechat_db_path=tmp_path / "wechat.db",
        state_db_path=tmp_path / "state.db",
        pipeline_enabled=False,
        cors_origins=["http://localhost:5173"],
        internal_annotation_enabled=False,
    )
    monkeypatch.setattr("app.main.get_settings", lambda: settings)
    app = create_app()
    paths = set(app.openapi()["paths"].keys())
    assert not any("macro-annotation" in path for path in paths)
    tags = {tag["name"] for tag in app.openapi().get("tags", [])}
    assert "macro-annotation" not in tags


def test_internal_app_registers_annotation_routes(tmp_path, monkeypatch):
    repo = AnnotationRepository(tmp_path / "ann.db")
    repo.init_schema()
    settings = SimpleNamespace(
        market_db_path=tmp_path / "market.db",
        news_csv_path=tmp_path / "news.csv",
        news_index_path=tmp_path / "news.db",
        reports_db_path=tmp_path / "reports.db",
        futures_db_path=tmp_path / "futures.db",
        indicator_db_path=tmp_path / "indicator.db",
        calendar_db_path=tmp_path / "cal.db",
        annotation_db_path=tmp_path / "ann.db",
        twitter_db_path=tmp_path / "twitter.db",
        wechat_db_path=tmp_path / "wechat.db",
        state_db_path=tmp_path / "state.db",
        pipeline_enabled=False,
        cors_origins=["http://localhost:5173"],
        internal_annotation_enabled=True,
    )
    monkeypatch.setattr("app.main.get_settings", lambda: settings)
    app = create_app()
    paths = set(app.openapi()["paths"].keys())
    assert "/api/v1/macro-annotation/events" in paths
    tags = {tag["name"] for tag in app.openapi().get("tags", [])}
    assert "macro-annotation" in tags


# ------------------------------------------------------------------ 角色权限
def test_enabled_feature_requires_credentials(tmp_path):
    client = TestClient(_build_app(tmp_path, enabled=True, users=USERS))
    assert client.get("/api/v1/macro-annotation/events").status_code == 401


def test_spec_also_requires_credentials(tmp_path):
    """标签规范同属内部接口，未登录不得读取枚举与口径。"""
    client = TestClient(_build_app(tmp_path, enabled=True, users=USERS))
    assert client.get("/api/v1/macro-annotation/spec").status_code == 401


def test_viewer_is_forbidden(tmp_path):
    app = _build_app(tmp_path, enabled=True, users=USERS)
    client = TestClient(app)
    assert client.get(
        "/api/v1/macro-annotation/events", headers=_token(app, "vic"),
    ).status_code == 403


def test_analyst_can_annotate_admin_can_review(tmp_path):
    app = _build_app(tmp_path, enabled=True, users=USERS)
    client = TestClient(app)
    alice = _token(app, "alice")
    carol = _token(app, "carol")

    events = client.get("/api/v1/macro-annotation/events", headers=alice).json()["items"]
    event_id = events[0]["event_id"]

    saved = client.put(
        f"/api/v1/macro-annotation/events/{event_id}/annotation",
        json={"label": LABEL, "action": "submit"},
        headers=alice,
    )
    assert saved.status_code == 200

    reviewed = client.post(
        f"/api/v1/macro-annotation/events/{event_id}/review",
        json={"label": LABEL, "action": "confirm",
              "expected_version": saved.json()["version"], "note": "复核通过"},
        headers=carol,
    )
    assert reviewed.status_code == 200
    assert reviewed.json()["status"] == "confirmed"


# ------------------------------------------------------------------ 关闭后数据保留
def test_disabling_feature_keeps_annotation_data(tmp_path):
    enabled_app = _build_app(tmp_path, enabled=True, users=USERS)
    client = TestClient(enabled_app)
    alice = _token(enabled_app, "alice")
    event_id = client.get(
        "/api/v1/macro-annotation/events", headers=alice,
    ).json()["items"][0]["event_id"]
    client.put(
        f"/api/v1/macro-annotation/events/{event_id}/annotation",
        json={"label": LABEL, "action": "save"},
        headers=alice,
    )

    # 用同一数据库路径重建一个“客户版”应用
    disabled_app = _build_app(tmp_path, enabled=False, users=USERS)
    disabled_client = TestClient(disabled_app)
    assert disabled_client.get(
        "/api/v1/macro-annotation/events", headers=_token(disabled_app, "carol"),
    ).status_code == 404

    # 标注、历史仍在库中
    connection = sqlite3.connect(tmp_path / "ann.db")
    try:
        assert connection.execute("SELECT COUNT(*) FROM macro_annotation").fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM macro_annotation_history"
        ).fetchone()[0] >= 1
    finally:
        connection.close()
