"""宏观标注 API：权限、分页、筛选、错误响应与导出。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.annotation.repository import AnnotationRepository
from app.annotation.service import AnnotationService
from app.api import annotation_router
from app.calendar_repository import CalendarRepository
from app.errors import register_exception_handlers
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


@pytest.fixture
def app(tmp_path):
    cal = CalendarRepository(tmp_path / "cal.db")
    cal.init_schema()
    cal.import_rows([
        _row("2024-01-02", "中国12月CPI数据"),
        _row("2024-01-03", "美国12月非农就业人口", country=701, fact="10", forecast="15"),
        _row("2024-01-04", "中国12月PMI数据", fact="50.3", forecast="50.1"),
    ])
    repo = AnnotationRepository(tmp_path / "ann.db")
    repo.init_schema()

    application = FastAPI()
    register_exception_handlers(application)
    application.state.settings = SimpleNamespace(
        auth_enabled=True,
        internal_annotation_enabled=True,
        jwt_secret="test-secret",
        jwt_algorithm="HS256",
        jwt_issuer="fund-archive-api",
    )
    application.state.auth_users = {
        "alice": AuthUser(username="alice", roles=("analyst",)),
        "bob": AuthUser(username="bob", roles=("analyst",)),
        "carol": AuthUser(username="carol", roles=("admin",)),
        "vic": AuthUser(username="vic", roles=("viewer",)),
    }
    application.state.annotation_service = AnnotationService(repo, cal)
    application.include_router(annotation_router)
    return application


def _token(app, username):
    user = app.state.auth_users[username]
    token, _ = create_access_token(
        user, secret="test-secret", algorithm="HS256",
        issuer="fund-archive-api", expire_minutes=30,
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client(app):
    return TestClient(app)


def _event_id(client, name):
    response = client.get(
        "/api/v1/macro-annotation/events",
        params={"keyword": name},
        headers=_token(client.app, "carol"),
    )
    assert response.status_code == 200
    return response.json()["items"][0]["event_id"]


# ------------------------------------------------------------------ 规范
def test_spec_exposes_v2_definition(client):
    response = client.get(
        "/api/v1/macro-annotation/spec", headers=_token(client.app, "alice")
    )
    assert response.status_code == 200
    body = response.json()
    assert body["spec_version"] == "macro-annotation-v3"
    assert body["score_min"] == -2 and body["score_max"] == 2
    assert {h["value"] for h in body["horizons"]} == {"short", "medium", "long"}
    assert {i["value"] for i in body["importances"]} == {"low", "medium", "high"}
    assert "horizon_definition" in body and "importance_definition" in body
    targets = {t["name"] for t in body["model_targets"]}
    assert {"event_type", "sentiment", "macro_meaning", "direction:equity",
            "intensity", "horizon", "importance"} <= targets
    # 枚举中文标签由服务端唯一提供
    assert any(item["label"] == "利好" for item in body["sentiments"])


# ------------------------------------------------------------------ 权限
def test_events_require_token(client):
    assert client.get("/api/v1/macro-annotation/events").status_code == 401


def test_viewer_cannot_annotate(client):
    headers = _token(client.app, "vic")
    eid = _event_id(client, "CPI")
    response = client.put(
        f"/api/v1/macro-annotation/events/{eid}/annotation",
        json={"label": LABEL, "action": "save"},
        headers=headers,
    )
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


def test_only_admin_can_review(client):
    alice = _token(client.app, "alice")
    carol = _token(client.app, "carol")
    eid = _event_id(client, "CPI")
    saved = client.put(
        f"/api/v1/macro-annotation/events/{eid}/annotation",
        json={"label": LABEL, "action": "submit"},
        headers=alice,
    )
    assert saved.status_code == 200
    version = saved.json()["version"]

    forbidden = client.post(
        f"/api/v1/macro-annotation/events/{eid}/review",
        json={"label": LABEL, "action": "confirm", "expected_version": version, "note": "通过"},
        headers=alice,
    )
    assert forbidden.status_code == 403

    confirmed = client.post(
        f"/api/v1/macro-annotation/events/{eid}/review",
        json={"label": LABEL, "action": "confirm", "expected_version": version, "note": "通过"},
        headers=carol,
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "confirmed"


# ------------------------------------------------------------------ 列表与筛选
def test_events_filter_and_pagination(client):
    headers = _token(client.app, "alice")
    all_events = client.get("/api/v1/macro-annotation/events", headers=headers)
    assert all_events.status_code == 200
    body = all_events.json()
    assert body["total"] == 3
    assert body["items"][0]["has_label"] is False
    assert body["items"][0]["period"]

    page = client.get(
        "/api/v1/macro-annotation/events", params={"limit": 1, "offset": 1}, headers=headers,
    )
    assert page.status_code == 200
    assert len(page.json()["items"]) == 1
    assert page.json()["total"] == 3

    # 分页上限：超过 500 被拒绝（422 参数校验或 400 统一错误封装）
    assert client.get(
        "/api/v1/macro-annotation/events", params={"limit": 501}, headers=headers,
    ).status_code in (400, 422)

    # 日期区间校验
    bad_range = client.get(
        "/api/v1/macro-annotation/events",
        params={"start": "2024-02-01", "end": "2024-01-01"},
        headers=headers,
    )
    assert bad_range.status_code == 400
    assert bad_range.json()["code"] == "INVALID_DATE_RANGE"

    # 非法枚举
    bad_status = client.get(
        "/api/v1/macro-annotation/events", params={"status": "unknown"}, headers=headers,
    )
    assert bad_status.status_code == 400

    # has_label 过滤
    eid = _event_id(client, "CPI")
    client.put(
        f"/api/v1/macro-annotation/events/{eid}/annotation",
        json={"label": LABEL, "action": "save"},
        headers=headers,
    )
    labelled = client.get(
        "/api/v1/macro-annotation/events", params={"has_label": "true"}, headers=headers,
    )
    assert labelled.json()["total"] == 1
    unlabelled = client.get(
        "/api/v1/macro-annotation/events", params={"has_label": "false"}, headers=headers,
    )
    assert unlabelled.json()["total"] == 2


# ------------------------------------------------------------------ 领取
def test_claim_conflict_and_release(client):
    alice = _token(client.app, "alice")
    bob = _token(client.app, "bob")
    eid = _event_id(client, "CPI")

    claimed = client.post(f"/api/v1/macro-annotation/events/{eid}/claim", headers=alice)
    assert claimed.status_code == 200
    assert claimed.json()["assignee"] == "alice"

    conflict = client.post(f"/api/v1/macro-annotation/events/{eid}/claim", headers=bob)
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "ANNOTATION_ALREADY_CLAIMED"

    denied = client.post(f"/api/v1/macro-annotation/events/{eid}/release", headers=bob)
    assert denied.status_code == 403

    released = client.post(f"/api/v1/macro-annotation/events/{eid}/release", headers=alice)
    assert released.status_code == 200
    assert released.json()["assignee"] is None

    assignments = client.get("/api/v1/macro-annotation/assignments", headers=alice)
    assert assignments.status_code == 200


# ------------------------------------------------------------------ 双人与详情
def test_peer_and_detail_agreement(client):
    alice = _token(client.app, "alice")
    bob = _token(client.app, "bob")
    eid = _event_id(client, "CPI")

    client.put(
        f"/api/v1/macro-annotation/events/{eid}/annotation",
        json={"label": LABEL, "action": "submit"},
        headers=alice,
    )
    peer_label = dict(LABEL)
    peer_label["asset_directions"] = {"equity": {"direction": "positive", "score": 1}}
    peer = client.post(
        f"/api/v1/macro-annotation/events/{eid}/peer",
        json={"label": peer_label},
        headers=bob,
    )
    assert peer.status_code == 200

    detail = client.get(f"/api/v1/macro-annotation/events/{eid}", headers=alice)
    assert detail.status_code == 200
    body = detail.json()
    assert body["agreement"]["has_conflict"] is True
    assert "direction:equity" in body["agreement"]["disagreements"]
    assert len(body["peers"]) == 1
    assert body["event"]["period"]
    assert body["event"]["release_at"]
    # 待复核状态下只允许复核动作，不允许再次 save
    assert "confirm" in body["allowed_actions"]
    assert "save" not in body["allowed_actions"]


def test_same_annotator_peer_rejected(client):
    alice = _token(client.app, "alice")
    eid = _event_id(client, "CPI")
    client.put(
        f"/api/v1/macro-annotation/events/{eid}/annotation",
        json={"label": LABEL, "action": "submit"},
        headers=alice,
    )
    response = client.post(
        f"/api/v1/macro-annotation/events/{eid}/peer",
        json={"label": LABEL},
        headers=alice,
    )
    assert response.status_code == 400
    assert response.json()["code"] == "ANNOTATION_PEER_SAME_ANNOTATOR"


# ------------------------------------------------------------------ 校验错误
def test_invalid_label_returns_clear_error(client):
    alice = _token(client.app, "alice")
    eid = _event_id(client, "CPI")
    response = client.put(
        f"/api/v1/macro-annotation/events/{eid}/annotation",
        json={
            "label": {**LABEL, "asset_directions": {"equity": {"direction": "positive", "score": 9}}},
            "action": "save",
        },
        headers=alice,
    )
    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "ANNOTATION_INVALID_FIELD"
    assert "评分" in body["message"]


def test_missing_rationale_on_submit(client):
    alice = _token(client.app, "alice")
    eid = _event_id(client, "CPI")
    response = client.put(
        f"/api/v1/macro-annotation/events/{eid}/annotation",
        json={"label": {**LABEL, "rationale": ""}, "action": "submit"},
        headers=alice,
    )
    assert response.status_code == 400
    assert response.json()["code"] == "ANNOTATION_RATIONALE_REQUIRED"


# ------------------------------------------------------------------ 统计 / 导出 / 抽检
def test_stats_and_distribution(client):
    alice = _token(client.app, "alice")
    eid = _event_id(client, "CPI")
    client.put(
        f"/api/v1/macro-annotation/events/{eid}/annotation",
        json={"label": LABEL, "action": "save"},
        headers=alice,
    )
    stats = client.get("/api/v1/macro-annotation/stats", headers=alice)
    assert stats.status_code == 200
    body = stats.json()
    assert body["total"] == 1
    assert body["pending_count"] == 2
    assert body["by_importance"]["high"] == 1

    distribution = client.get(
        "/api/v1/macro-annotation/labels/distribution", headers=alice,
    )
    assert distribution.status_code == 200
    assert distribution.json()["sample_count"] == 0  # 未确认样本不计入默认分布


def test_export_requires_admin_and_sets_filename(client):
    alice = _token(client.app, "alice")
    carol = _token(client.app, "carol")
    eid = _event_id(client, "CPI")
    client.put(
        f"/api/v1/macro-annotation/events/{eid}/annotation",
        json={"label": LABEL, "action": "save"},
        headers=alice,
    )
    assert client.get("/api/v1/macro-annotation/export", headers=alice).status_code == 403

    response = client.get("/api/v1/macro-annotation/export", headers=carol)
    assert response.status_code == 200
    assert "macro-annotations-" in response.headers["content-disposition"]
    assert response.text.startswith("event_id")

    json_export = client.get("/api/v1/macro-annotation/export", params={"fmt": "json"}, headers=carol)
    assert json_export.status_code == 200
    assert json_export.headers["content-type"].startswith("application/json")


def test_quality_sample_admin_only(client):
    alice = _token(client.app, "alice")
    carol = _token(client.app, "carol")
    assert client.get("/api/v1/macro-annotation/quality/sample", headers=alice).status_code == 403
    response = client.get(
        "/api/v1/macro-annotation/quality/sample", params={"size": 5}, headers=carol,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 0
    assert body["items"] == []


# ------------------------------------------------------------------ 模型
def _seed_confirmed(client, count=12):
    """直接写入已确认样本，用于让至少一个训练目标达到训练条件。"""
    repo = client.app.state.annotation_service._repo
    for i in range(count):
        direction = "negative" if i % 2 == 0 else "positive"
        repo.upsert_annotation(
            event_id=f"seed-{i:02d}",
            expected_version=None,
            data={
                "status": "confirmed",
                "event_type": "economic_data" if i % 3 else "central_bank",
                "sentiment": "negative" if i % 2 == 0 else "positive",
                "macro_meaning": ["inflation_up"] if i % 2 == 0 else ["growth_down"],
                "asset_directions": {"equity": {"direction": direction, "score": -1 if i % 2 == 0 else 1}},
                "horizon": "short" if i % 2 == 0 else "medium",
                "importance": "high" if i % 4 == 0 else "medium",
                "confidence": "medium",
                "rationale": "种子样本：用于验证训练链路",
                "release_at": f"2024-01-{i + 1:02d}T09:00:00",
                "spec_version": "macro-annotation-v3",
            },
            actor="seed",
            action="save",
        )


def test_model_endpoints_and_permissions(client):
    alice = _token(client.app, "alice")
    carol = _token(client.app, "carol")

    # 一条走完整流程的样本 + 若干已确认种子样本，保证有目标可训练
    eid = _event_id(client, "CPI")
    saved = client.put(
        f"/api/v1/macro-annotation/events/{eid}/annotation",
        json={"label": LABEL, "action": "submit"},
        headers=alice,
    )
    client.post(
        f"/api/v1/macro-annotation/events/{eid}/review",
        json={"label": LABEL, "action": "confirm",
              "expected_version": saved.json()["version"], "note": "通过"},
        headers=carol,
    )
    _seed_confirmed(client)

    assert client.post("/api/v1/macro-annotation/models/train", headers=alice).status_code == 403
    trained = client.post("/api/v1/macro-annotation/models/train", headers=carol)
    assert trained.status_code == 200
    run = trained.json()
    version = run["model_version"]
    assert run["is_active"] is False
    assert run["targets"]

    runs = client.get("/api/v1/macro-annotation/models/runs", headers=carol)
    assert runs.status_code == 200
    assert runs.json()[0]["model_version"] == version

    detail = client.get(f"/api/v1/macro-annotation/models/{version}", headers=carol)
    assert detail.status_code == 200
    assert detail.json()["targets"]

    errors = client.get(f"/api/v1/macro-annotation/models/{version}/errors", headers=carol)
    assert errors.status_code == 200
    assert "errors" in errors.json()

    comparison = client.get(
        "/api/v1/macro-annotation/models/compare",
        params={"model_version": version, "baseline_version": version},
        headers=carol,
    )
    assert comparison.status_code == 200
    assert comparison.json()["targets"]

    activated = client.post(
        f"/api/v1/macro-annotation/models/{version}/activate", headers=carol,
    )
    assert activated.status_code == 200
    assert client.get(
        "/api/v1/macro-annotation/models/active", headers=carol,
    ).json()["model_version"] == version

    prediction = client.post(
        f"/api/v1/macro-annotation/events/{eid}/predict", headers=alice,
    )
    assert prediction.status_code == 200
    body = prediction.json()
    assert body["model_version"] == version
    assert body["confidence_source"] == "similarity_margin"


def test_suggest_returns_evidence(client):
    alice = _token(client.app, "alice")
    eid = _event_id(client, "CPI")
    response = client.post(f"/api/v1/macro-annotation/events/{eid}/suggest", headers=alice)
    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "rule"
    assert body["evidence"]["matched_rule"]
    assert body["horizon"] in ("short", "medium", "long")
    assert body["importance"] in ("low", "medium", "high")


def test_unknown_event_returns_404(client):
    alice = _token(client.app, "alice")
    response = client.get("/api/v1/macro-annotation/events/not-exists", headers=alice)
    assert response.status_code == 404
    assert response.json()["code"] == "ANNOTATION_EVENT_NOT_FOUND"
