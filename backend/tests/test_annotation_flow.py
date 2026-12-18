"""标注流程：领取、双人标注、仲裁、审计、统计、一致性、抽检与导出。"""
from __future__ import annotations

import pytest

from app.annotation.repository import AnnotationRepository
from app.annotation.service import AnnotationService
from app.calendar_repository import CalendarRepository
from app.errors import ApiError


def _row(date, name, country=601, fact="3.5", forecast="3.0", former="3.0"):
    return {
        "IndicatorName": name,
        "OccurDate": f"{date} 00:00:00",
        "OccurTime": "09:00",
        "HomeCountry": country,
        "IndicatorFormer": former,
        "IndicatorForecast": forecast,
        "IndicatorFact": fact,
    }


@pytest.fixture
def cal_repo(tmp_path):
    repo = CalendarRepository(tmp_path / "cal.db")
    repo.init_schema()
    repo.import_rows([
        _row("2024-01-02", "中国12月CPI数据", fact="3.5", forecast="3.0"),
        _row("2024-01-03", "美国12月非农就业人口", country=701, fact="10", forecast="15"),
        _row("2024-01-04", "中国12月PMI数据", fact="50.3", forecast="50.1"),
        _row("2024-01-05", "美联储降息25个基点", fact=None, forecast=None, former=None),
    ])
    return repo


@pytest.fixture
def repo(tmp_path):
    repository = AnnotationRepository(tmp_path / "ann.db")
    repository.init_schema()
    return repository


@pytest.fixture
def service(repo, cal_repo):
    return AnnotationService(repo, cal_repo)


def _eid(cal_repo, name):
    for row in cal_repo.query_events(limit=50):
        if row["indicator_name"] == name:
            return row["event_id"]
    raise AssertionError(name)


LABEL = {
    "event_type": "economic_data",
    "sentiment": "negative",
    "macro_meaning": ["inflation_up", "tightening"],
    "asset_directions": {
        "equity": {"direction": "negative", "score": -1},
        "bond": {"direction": "negative", "score": -1},
        "commodity": {"direction": "positive", "score": 1},
        "fx": {"direction": "uncertain", "score": None},
    },
    "horizon": "short",
    "importance": "high",
    "confidence": "medium",
    "rationale": "CPI 高于预期，通胀上行推升紧缩预期，权益估值承压",
}


# ------------------------------------------------------------------ 领取
def test_claim_conflict_and_takeover(service, cal_repo):
    eid = _eid(cal_repo, "中国12月CPI数据")
    claimed = service.claim(eid, actor="alice")
    assert claimed["assignee"] == "alice"
    assert claimed["status"] == "draft"

    with pytest.raises(ApiError) as exc:
        service.claim(eid, actor="bob")
    assert exc.value.status_code == 409

    taken = service.claim(eid, actor="bob", allow_takeover=True)
    assert taken["assignee"] == "bob"


def test_release_claim_permission(service, cal_repo):
    eid = _eid(cal_repo, "中国12月CPI数据")
    service.claim(eid, actor="alice")
    with pytest.raises(ApiError) as exc:
        service.release_claim(eid, actor="bob")
    assert exc.value.status_code == 403
    released = service.release_claim(eid, actor="alice")
    assert released["assignee"] is None


def test_annotate_blocked_when_claimed_by_other(service, cal_repo):
    eid = _eid(cal_repo, "中国12月CPI数据")
    service.claim(eid, actor="alice")
    with pytest.raises(ApiError) as exc:
        service.save_annotation(event_id=eid, label=LABEL, actor="bob", action="save")
    assert exc.value.status_code == 409


# ------------------------------------------------------------------ 校验
def test_rationale_required_on_submit(service, cal_repo):
    eid = _eid(cal_repo, "中国12月CPI数据")
    with pytest.raises(ApiError) as exc:
        service.save_annotation(event_id=eid, label={**LABEL, "rationale": ""}, actor="a", action="submit")
    assert exc.value.code == "ANNOTATION_RATIONALE_REQUIRED"


def test_model_only_rationale_rejected(service, cal_repo):
    eid = _eid(cal_repo, "中国12月CPI数据")
    with pytest.raises(ApiError):
        service.save_annotation(
            event_id=eid, label={**LABEL, "rationale": "模型认为"}, actor="a", action="submit",
        )


def test_mixed_direction_score_rejected(service, cal_repo):
    eid = _eid(cal_repo, "中国12月CPI数据")
    bad = {**LABEL, "asset_directions": {"equity": {"direction": "mixed", "score": -1}}}
    with pytest.raises(ApiError) as exc:
        service.save_annotation(event_id=eid, label=bad, actor="a", action="save")
    assert exc.value.code == "ANNOTATION_SCORE_NOT_ALLOWED"


def test_invalid_timestamp_rejected(service, cal_repo):
    eid = _eid(cal_repo, "中国12月CPI数据")
    with pytest.raises(ApiError) as exc:
        service.save_annotation(
            event_id=eid, label={**LABEL, "release_at": "2024/01/02"}, actor="a", action="save",
        )
    assert exc.value.code == "ANNOTATION_INVALID_TIMESTAMP"


# ------------------------------------------------------------------ 双人与仲裁
def test_peer_same_annotator_rejected(service, cal_repo):
    eid = _eid(cal_repo, "中国12月CPI数据")
    service.save_annotation(event_id=eid, label=LABEL, actor="alice", action="submit")
    with pytest.raises(ApiError) as exc:
        service.submit_peer(eid, annotator="alice", label=LABEL)
    assert exc.value.code == "ANNOTATION_PEER_SAME_ANNOTATOR"


def test_dual_annotation_conflict_and_arbitration(service, cal_repo):
    eid = _eid(cal_repo, "中国12月CPI数据")
    service.save_annotation(event_id=eid, label=LABEL, actor="alice", action="submit")
    peer_label = {
        **LABEL,
        "asset_directions": {"equity": {"direction": "positive", "score": 1}},
        "horizon": "medium",
        "rationale": "通胀主要由食品扰动，权益影响有限",
    }
    service.submit_peer(eid, annotator="bob", label=peer_label)

    detail = service.get_event_detail(eid)
    assert len(detail["peers"]) == 1
    assert detail["agreement"]["available"] is True
    assert detail["agreement"]["has_conflict"] is True
    assert "direction:equity" in detail["agreement"]["disagreements"]
    assert "horizon" in detail["agreement"]["disagreements"]

    current = detail["annotation"]
    confirmed = service.save_annotation(
        event_id=eid,
        label=LABEL,
        actor="carol",
        action="arbitrate",
        expected_version=current["version"],
        note="以通胀-紧缩传导为准，维持权益负面",
    )
    assert confirmed["status"] == "confirmed"
    # 仲裁意见与双方标签必须进入审计
    history = service._repo.list_history(eid)
    arbitration = [h for h in history if h["action"] == "arbitrate"][0]
    assert "双人标注分歧" in (arbitration["note"] or "")
    assert "direction:equity" in (arbitration["note"] or "")


# ------------------------------------------------------------------ 状态机与保护
def test_review_requires_note_for_reject(service, cal_repo):
    eid = _eid(cal_repo, "中国12月CPI数据")
    ann = service.save_annotation(event_id=eid, label=LABEL, actor="a", action="submit")
    with pytest.raises(ApiError) as exc:
        service.save_annotation(
            event_id=eid, label=LABEL, actor="r", action="reject",
            expected_version=ann["version"],
        )
    assert exc.value.code == "ANNOTATION_NOTE_REQUIRED"


def test_confirmed_not_overwritten_by_suggestion(service, cal_repo):
    eid = _eid(cal_repo, "中国12月CPI数据")
    ann = service.save_annotation(event_id=eid, label=LABEL, actor="a", action="submit")
    service.save_annotation(
        event_id=eid, label=LABEL, actor="r", action="confirm",
        expected_version=ann["version"], note="复核通过",
    )
    service.suggest(eid)
    detail = service.get_event_detail(eid)
    assert detail["annotation"]["status"] == "confirmed"
    assert detail["annotation"]["macro_meaning"] == LABEL["macro_meaning"]
    assert detail["annotation"]["asset_directions"]["equity"]["direction"] == "negative"
    assert any(p["source"] == "rule" for p in detail["predictions"])


def test_confirmed_revise_creates_new_version(service, cal_repo):
    eid = _eid(cal_repo, "中国12月CPI数据")
    ann = service.save_annotation(event_id=eid, label=LABEL, actor="a", action="submit")
    confirmed = service.save_annotation(
        event_id=eid, label=LABEL, actor="r", action="confirm",
        expected_version=ann["version"], note="通过",
    )
    revised = service.save_annotation(
        event_id=eid, label={**LABEL, "horizon": "medium"}, actor="r", action="revise",
        expected_version=confirmed["version"], note="期限需要调整",
    )
    assert revised["status"] == "draft"
    assert revised["version"] == confirmed["version"] + 1
    history = service._repo.list_history(eid)
    assert any(h["version"] == confirmed["version"] for h in history)


def test_optimistic_lock_conflict(service, cal_repo):
    eid = _eid(cal_repo, "中国12月CPI数据")
    ann = service.save_annotation(event_id=eid, label=LABEL, actor="a", action="save")
    with pytest.raises(ApiError) as exc:
        service.save_annotation(
            event_id=eid, label=LABEL, actor="b", action="save",
            expected_version=ann["version"] - 1,
        )
    assert exc.value.status_code == 409


# ------------------------------------------------------------------ 统计 / 一致性
def _confirm(service, cal_repo, name, label, actor="alice"):
    eid = _eid(cal_repo, name)
    ann = service.save_annotation(event_id=eid, label=label, actor=actor, action="submit")
    return service.save_annotation(
        event_id=eid, label=label, actor="reviewer", action="confirm",
        expected_version=ann["version"], note="复核通过",
    )


def test_stats_counts_and_distribution(service, cal_repo):
    _confirm(service, cal_repo, "中国12月CPI数据", LABEL)
    eid = _eid(cal_repo, "中国12月PMI数据")
    service.save_annotation(event_id=eid, label=LABEL, actor="a", action="submit")

    stats = service.stats()
    assert stats["total"] == 2
    assert stats["confirmed_count"] == 1
    assert stats["submitted_count"] == 1
    assert stats["by_event_type"]["economic_data"] == 2
    assert stats["by_importance"]["high"] == 2
    assert stats["total_calendar_events"] >= 4

    distribution = service.label_distribution()
    assert distribution["sample_count"] == 1
    assert distribution["fields"]["direction:equity"] == {"negative": 1}


def test_agreement_kappa_known_case(service, cal_repo):
    """两名标注者对 4 条事件标注，3 条一致，k 值可手算校验。"""
    names = ["中国12月CPI数据", "美国12月非农就业人口", "中国12月PMI数据", "美联储降息25个基点"]
    labels_a = ["economic_data", "economic_data", "economic_data", "central_bank"]
    labels_b = ["economic_data", "economic_data", "central_bank", "central_bank"]
    for name, la, lb in zip(names, labels_a, labels_b):
        eid = _eid(cal_repo, name)
        label = {**LABEL, "event_type": la}
        ann = service.save_annotation(event_id=eid, label=label, actor="alice", action="submit")
        service.save_annotation(
            event_id=eid, label=label, actor="reviewer", action="confirm",
            expected_version=ann["version"], note="通过",
        )
        service.submit_peer(eid, annotator="bob", label={**LABEL, "event_type": lb})

    agreement = service.agreement()
    field = agreement["fields"]["event_type"]
    assert agreement["pair_count"] == 4
    assert field["sample_count"] == 4
    assert field["observed_agreement"] == pytest.approx(0.75)
    assert field["cohen_kappa"] == pytest.approx(0.5)


# ------------------------------------------------------------------ 抽检 / 导出
def test_quality_sample_prioritises_risk(service, cal_repo):
    _confirm(service, cal_repo, "中国12月CPI数据", {**LABEL, "confidence": "low"})
    _confirm(service, cal_repo, "中国12月PMI数据", {**LABEL, "confidence": "high", "importance": "low"})
    sample = service.quality_sample(size=2)
    assert sample["total"] == 2
    reasons = {item["event_id"]: item["sample_reasons"] for item in sample["items"]}
    cpi_id = _eid(cal_repo, "中国12月CPI数据")
    assert "低置信度" in reasons[cpi_id]


def test_export_csv_and_json(service, cal_repo):
    _confirm(service, cal_repo, "中国12月CPI数据", LABEL)
    name, content, media = service.export(fmt="csv")
    assert name.endswith(".csv")
    assert media.startswith("text/csv")
    header = content.splitlines()[0]
    assert "event_id" in header and "equity_direction" in header and "horizon" in header
    assert "中国12月CPI数据" not in content  # 导出标注数据，不含日历标题

    name, content, media = service.export(fmt="json")
    assert name.endswith(".json")
    assert media == "application/json"
    assert '"event_type": "economic_data"' in content


def test_init_schema_is_idempotent(tmp_path):
    repository = AnnotationRepository(tmp_path / "ann.db")
    repository.init_schema()
    repository.init_schema()
    repository.try_claim("evt-1", "alice", spec_version="macro-annotation-v3")
    assert repository.get_annotation("evt-1")["assignee"] == "alice"

