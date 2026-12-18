"""多目标模型训练、切分、排除、基线、产物与启用回滚测试。"""
from __future__ import annotations

import pytest

from app.annotation.repository import AnnotationRepository
from app.annotation.service import AnnotationService
from app.calendar_repository import CalendarRepository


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


def _build(tmp_path, count=40):
    cal = CalendarRepository(tmp_path / "cal.db")
    cal.init_schema()
    repo = AnnotationRepository(tmp_path / "ann.db")
    repo.init_schema()

    rows = []
    names: list[str] = []
    for i in range(count):
        base = "中国CPI数据" if i % 2 == 0 else "美国非农就业"
        date = f"2024-{1 + (i // 28) % 12:02d}-{1 + i % 28:02d}"
        name = f"{base}-{date}"
        names.append(name)
        rows.append(_row(date, name, fact="3.5" if i % 2 == 0 else "10",
                         forecast="3.0" if i % 2 == 0 else "15"))
    cal.import_rows(rows)
    events = {r["indicator_name"]: r["event_id"] for r in cal.query_events(limit=200)}

    for i, name in enumerate(names):
        date = f"2024-{1 + (i // 28) % 12:02d}-{1 + i % 28:02d}"
        direction = "negative" if i % 2 == 0 else "positive"
        repo.upsert_annotation(
            event_id=events[name],
            expected_version=None,
            data={
                "status": "confirmed",
                "event_type": "economic_data" if i % 4 else "central_bank",
                "sentiment": "negative" if i % 2 == 0 else "positive",
                "macro_meaning": ["inflation_up"] if i % 2 == 0 else ["growth_down"],
                "asset_directions": {
                    "equity": {"direction": direction, "score": -1 if i % 2 == 0 else 1},
                    "bond": {"direction": "negative" if i % 2 == 0 else "positive", "score": -1},
                    "fx": {"direction": "uncertain", "score": None},
                },
                "horizon": "short" if i % 4 else "medium",
                "importance": "high" if i % 5 == 0 else "medium",
                "confidence": "medium",
                "rationale": "测试样本：CPI 高于预期，通胀上行压制估值",
                "release_at": f"{date}T09:00:00",
                "spec_version": "macro-annotation-v3",
            },
            actor="seed",
            action="save",
        )
    return cal, repo, events


@pytest.fixture
def built(tmp_path):
    cal, repo, events = _build(tmp_path)
    return AnnotationService(repo, cal), cal, repo, events


def test_only_confirmed_enters_training(built):
    service, _cal, repo, events = built
    # 追加一条仅草稿的样本，不应进入训练
    draft_id = list(events.values())[0]
    repo.upsert_annotation(
        event_id="draft-only",
        expected_version=None,
        data={"status": "draft", "event_type": "other", "spec_version": "macro-annotation-v3"},
        actor="a", action="save",
    )
    run = service.train(actor="trainer")
    assert run["sample_count"] == 40
    confirmed_ids = {a["event_id"] for a in repo.list_confirmed_annotations()}
    assert "draft-only" not in confirmed_ids
    assert draft_id in confirmed_ids


def test_multi_target_training_and_per_target_stats(built):
    service, *_ = built
    run = service.train(actor="trainer")
    targets = run["targets"]
    # 至少这些目标完成训练
    for name in ("event_type", "sentiment", "direction:equity", "direction:bond",
                 "macro_meaning", "horizon", "importance", "intensity"):
        assert name in targets
        detail = targets[name]
        assert detail["train_samples"] > 0
        assert detail["label_distribution"], f"{name} 缺少标签分布"
    # 缺少样本的目标必须显式标记，而不是静默成功
    assert targets["direction:fx"]["status"] in ("insufficient_samples", "insufficient_classes")
    assert targets["direction:commodity"]["status"] in ("insufficient_samples", "insufficient_classes")
    # 每个已训练目标都要有指标与基线对照
    trained = [d for d in targets.values() if d["status"] == "trained"]
    assert trained
    for detail in trained:
        assert detail["metrics"]
        assert detail["baseline_metrics"]
        assert detail["baseline_metrics"]["name"] in ("rule", "majority_class", "most_frequent_label_set")
    assert run["metrics"]["summary"]["targets_trained"] == len(trained)


def test_release_at_excluded_and_reported(tmp_path):
    cal, repo, events = _build(tmp_path, count=20)
    service = AnnotationService(repo, cal)
    repo.upsert_annotation(
        event_id="bad-missing",
        expected_version=None,
        data={"status": "confirmed", "event_type": "other",
              "spec_version": "macro-annotation-v3", "release_at": None},
        actor="a", action="save",
    )
    repo.upsert_annotation(
        event_id="bad-invalid",
        expected_version=None,
        data={"status": "confirmed", "event_type": "other",
              "spec_version": "macro-annotation-v3", "release_at": "2024-13-40"},
        actor="a", action="save",
    )
    run = service.train(actor="trainer")
    assert run["sample_count"] == 22
    assert run["excluded_count"] == 2
    reasons = {s["reason"] for s in run["excluded_samples"]}
    assert "release_at_missing" in reasons
    assert "release_at_invalid" in reasons
    assert any("排除 2 条" in w for w in run["warnings"])


def test_group_split_has_no_leakage(built):
    """同一事件组（同公布日+同指标名）不得同时出现在训练集与测试集。"""
    service, cal, repo, events = built
    run = service.train(actor="trainer")
    assert run["train_count"] + run["test_count"] + run["excluded_count"] == run["sample_count"]
    assert run["test_start"] >= run["train_end"]

    # 近重复文本：同一公布日的相同文本会被并入同一组
    from app.annotation.model import _event_text, _group_key, _split_by_group

    duplicate = {
        "event_id": "dup-1",
        "release_at": "2024-01-02T09:00:00",
        "indicator_name": "中国CPI数据0",
        "indicator_fact": 3.5,
        "indicator_forecast": 3.0,
        "home_country": 601,
    }
    twin = {**duplicate, "event_id": "dup-2"}
    assert _group_key(duplicate) == _group_key(twin)
    train, test, excluded, note = _split_by_group([duplicate, twin], 0.5)
    assert not (train and test), "同一事件组的样本被切到两侧"
    assert excluded == []


def test_small_sample_warning_when_below_threshold(tmp_path):
    cal, repo, events = _build(tmp_path, count=8)
    service = AnnotationService(repo, cal)
    run = service.train(actor="trainer")
    assert any("低于最小训练样本数" in w for w in run["warnings"])


def test_artifact_prediction_and_errors(built):
    service, cal, repo, events = built
    run = service.train(actor="trainer")
    version = run["model_version"]

    event_id = next(iter(events.values()))
    prediction = service.predict_with_model(event_id, model_version=version)
    assert prediction["model_version"] == version
    assert prediction["confidence_source"] == "similarity_margin"
    assert prediction["targets"]
    for detail in prediction["targets"].values():
        assert detail["confidence"] in ("low", "medium", "high")
        assert "margin" in detail and "evidence" in detail

    # 预测只写预测表，不改人工标签
    annotation = repo.get_annotation(event_id)
    assert annotation["status"] == "confirmed"

    errors = service.model_errors(version)
    assert errors["model_version"] == version
    assert isinstance(errors["errors"], dict)

    stored = repo.get_artifact(version)
    assert stored is not None
    assert stored["payload"]["targets"]


def test_activate_compare_and_rollback(built):
    service, *_ = built
    first = service.train(actor="t1")
    second = service.train(actor="t2")
    assert first["model_version"] != second["model_version"]

    activated = service.activate_model(first["model_version"], actor="admin")
    assert activated["is_active"] is True
    assert service.get_active_model()["model_version"] == first["model_version"]

    comparison = service.compare_models(second["model_version"], first["model_version"])
    assert comparison["model_version"] == second["model_version"]
    assert comparison["baseline_version"] == first["model_version"]
    assert comparison["targets"]

    # 回滚：重新启用旧版本
    service.activate_model(first["model_version"], actor="admin")
    assert service.get_active_model()["model_version"] == first["model_version"]

    with pytest.raises(Exception):
        service.activate_model("not-exists", actor="admin")


def test_training_does_not_modify_confirmed_labels(built):
    service, _cal, repo, _events = built
    before = {a["event_id"]: a["version"] for a in repo.list_confirmed_annotations()}
    run = service.train(actor="trainer")
    service.activate_model(run["model_version"], actor="admin")
    event_id = next(iter(before))
    service.predict_with_model(event_id)
    after = {a["event_id"]: a["version"] for a in repo.list_confirmed_annotations()}
    assert before == after
