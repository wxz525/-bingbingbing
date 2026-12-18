"""宏观事件人工标注功能测试。"""
from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.annotation.repository import AnnotationRepository
from app.annotation.service import AnnotationService, SPEC_VERSION
from app.annotation.spec import MIN_TRAIN_SAMPLES
from app.annotation.tagger import extract_period, rule_suggest
from app.calendar_repository import CalendarRepository
from app.errors import register_exception_handlers
from app.api import annotation_router


def _row(date="2024-01-02", time="9:00", name="中国12月CPI数据", country=601,
         former="3.0", forecast="3.2", fact="3.5"):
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
def cal_repo(tmp_path):
    repo = CalendarRepository(tmp_path / "cal.db")
    repo.init_schema()
    repo.import_rows([
        _row(date="2024-01-02", name="中国12月CPI数据", fact="3.5", forecast="3.2"),
        _row(date="2024-01-03", name="美国12月非农就业人口", fact="10", forecast="15"),
        _row(date="2024-01-04", name="美联储降息25个基点", fact=None, forecast=None, former=None),
        _row(date="2024-01-05", name="中国12月PMI数据", fact="50.3", forecast="50.1"),
    ])
    return repo


@pytest.fixture
def annotation_repo(tmp_path):
    repo = AnnotationRepository(tmp_path / "ann.db")
    repo.init_schema()
    return repo


@pytest.fixture
def service(cal_repo, annotation_repo):
    return AnnotationService(annotation_repo, cal_repo)


def _event_id(cal_repo, name):
    for r in cal_repo.query_events(limit=100):
        if r["indicator_name"] == name:
            return r["event_id"]
    raise AssertionError(f"event not found: {name}")


# ------------------------------------------------------------------ 1. 枚举与评分边界
def test_score_and_enum_validation(service):
    eid = _event_id(service._calendar, "中国12月CPI数据")
    # 评分越界
    with pytest.raises(Exception) as exc:
        service.save_annotation(
            event_id=eid,
            label={"asset_directions": {"equity": {"direction": "positive", "score": 5}}},
            actor="u", action="save",
        )
    assert "评分" in str(exc.value) or "SCORE" in str(exc.value).upper()
    # 非法事件类型
    with pytest.raises(Exception):
        service.save_annotation(
            event_id=eid,
            label={"event_type": "not_a_type"},
            actor="u", action="save",
        )


# ------------------------------------------------------------------ 2. 状态流转
def test_status_transitions(service):
    eid = _event_id(service._calendar, "中国12月CPI数据")
    ann = service.save_annotation(
        event_id=eid,
        label={"event_type": "economic_data", "sentiment": "negative",
               "rationale": "CPI 高于预期，通胀上行压制估值"},
        actor="annotator1", action="save",
    )
    assert ann["status"] == "draft"
    ann = service.save_annotation(
        event_id=eid,
        label={"event_type": "economic_data", "sentiment": "negative",
               "rationale": "CPI 高于预期，通胀上行压制估值"},
        actor="annotator1", action="submit", expected_version=ann["version"],
    )
    assert ann["status"] == "submitted"
    # 不允许从 submitted 直接 submit
    with pytest.raises(Exception):
        service.save_annotation(
            event_id=eid,
            label={"event_type": "economic_data"},
            actor="annotator1", action="submit", expected_version=ann["version"],
        )
    # 确认
    ann = service.save_annotation(
        event_id=eid,
        label={"event_type": "economic_data", "sentiment": "negative",
               "rationale": "CPI 高于预期，通胀上行压制估值"},
        actor="reviewer1", action="confirm", expected_version=ann["version"],
    )
    assert ann["status"] == "confirmed"
    assert ann["reviewer"] == "reviewer1"


# ------------------------------------------------------------------ 3. 已确认标签不会被模型预测覆盖
def test_prediction_does_not_override_confirmed(service):
    eid = _event_id(service._calendar, "中国12月CPI数据")
    service.save_annotation(
        event_id=eid,
        label={"event_type": "economic_data", "macro_meaning": ["inflation_up"],
               "asset_directions": {"equity": {"direction": "negative", "score": -1}},
               "rationale": "CPI 高于预期，通胀上行，权益估值承压"},
        actor="a", action="submit",
    )
    ann = service.save_annotation(
        event_id=eid,
        label={"event_type": "economic_data", "macro_meaning": ["inflation_up"],
               "asset_directions": {"equity": {"direction": "negative", "score": -1}},
               "rationale": "CPI 高于预期，通胀上行，权益估值承压"},
        actor="r", action="confirm",
    )
    # 生成建议
    suggestion = service.suggest(eid)
    assert suggestion["source"] == "rule"
    # 已确认标签保持不变
    detail = service.get_event_detail(eid)
    assert detail["annotation"]["macro_meaning"] == ["inflation_up"]
    assert detail["annotation"]["asset_directions"]["equity"]["direction"] == "negative"
    # 建议存在但未覆盖
    assert any(p["model_version"] == "rule-v1" for p in detail["predictions"])


# ------------------------------------------------------------------ 4. 只有已确认样本进入训练集
def test_only_confirmed_enters_training(service):
    eid1 = _event_id(service._calendar, "中国12月CPI数据")
    eid2 = _event_id(service._calendar, "美国12月非农就业人口")
    eid3 = _event_id(service._calendar, "中国12月PMI数据")
    base = {"asset_directions": {"equity": {"direction": "negative", "score": -1}},
            "rationale": "CPI 高于预期，通胀上行，权益估值承压"}
    for eid in (eid1, eid2, eid3):
        service.save_annotation(event_id=eid, label=base, actor="a", action="submit")
    # 只确认 eid1
    service.save_annotation(event_id=eid1, label=base, actor="r", action="confirm")
    confirmed = service._repo.list_confirmed_annotations()
    assert len(confirmed) == 1
    assert confirmed[0]["event_id"] == eid1


# ------------------------------------------------------------------ 5. 时间切分不泄漏未来信息
def test_time_based_split_no_leakage(tmp_path, annotation_repo):
    # 直接构造一批已确认样本，按 release_at 排序
    for i, direction in enumerate(["negative"] * 8 + ["positive"] * 4):
        eid = f"evt-{i:02d}"
        annotation_repo.upsert_annotation(
            event_id=eid, expected_version=None,
            data={
                "status": "confirmed",
                "asset_directions": json.dumps({"equity": {"direction": direction, "score": -1 if direction == "negative" else 1}}),
                "macro_meaning": json.dumps([]),
                "release_at": f"2024-01-{i+1:02d}T00:00:00",
                "spec_version": SPEC_VERSION,
            },
            actor="a", action="save",
        )
    service = AnnotationService(annotation_repo, None)
    # 注入事件文本：直接调用 run_training 用 annotation 数据
    from app.annotation.model import run_training
    samples = service._repo.list_confirmed_annotations()
    for s in samples:
        s["indicator_name"] = "事件" + s["event_id"]
        s["indicator_fact"] = "1"
        s["indicator_forecast"] = "0"
        s["indicator_former"] = "0"
    result = run_training(samples, spec_version=SPEC_VERSION)
    # 测试集必须是时间上最晚的一段
    assert result["test_count"] > 0
    assert result["test_start"] >= result["train_end"]


# ------------------------------------------------------------------ 6. 并发冲突 / 去重
def test_optimistic_lock_conflict(service):
    eid = _event_id(service._calendar, "中国12月CPI数据")
    ann = service.save_annotation(
        event_id=eid, label={"event_type": "economic_data"},
        actor="u1", action="save",
    )
    # 用过期版本保存
    with pytest.raises(Exception):
        service.save_annotation(
            event_id=eid, label={"event_type": "central_bank"},
            actor="u2", action="save", expected_version=ann["version"] - 1,
        )
    # 去重：同一 event_id 只有一条标注
    all_ann, _ = service._repo.list_annotations()
    assert sum(1 for a in all_ann if a["event_id"] == eid) == 1


# ------------------------------------------------------------------ 7. 否定 / 转折 / 多空并存 / 缺失预期值
def test_rule_suggest_edge_cases():
    # 无预期值
    no_forecast = rule_suggest({"indicator_name": "中国12月CPI数据", "indicator_fact": 3.5, "indicator_forecast": None, "indicator_former": 3.0})
    assert no_forecast["sentiment"] == "uncertain"
    assert no_forecast["confidence"] == "low"
    # CPI 数据走高：通胀上行，权益偏负面，对相关行业偏利空
    cpi_above = rule_suggest({"indicator_name": "中国12月CPI数据", "indicator_fact": 3.5, "indicator_forecast": 3.0, "indicator_former": 3.0})
    assert cpi_above["sentiment"] == "negative"
    assert "inflation_up" in cpi_above["macro_meaning"]
    assert cpi_above["asset_directions"]["equity"]["direction"] == "negative"
    assert cpi_above["asset_directions"]["commodity"]["direction"] == "positive"
    # 转折 / 引用 -> mixed
    turning = rule_suggest({"indicator_name": "央行称降息但仍需观察通胀", "indicator_fact": None, "indicator_forecast": None, "indicator_former": None})
    # 降息命中政策规则，但含“但”→ 混合
    assert turning["event_type"] == "central_bank"
    assert turning["asset_directions"]["equity"]["direction"] == "mixed"


# ------------------------------------------------------------------ 8. 模型评估与小样本提示
def test_small_sample_warning(service):
    eid = _event_id(service._calendar, "中国12月CPI数据")
    service.save_annotation(
        event_id=eid,
        label={"asset_directions": {"equity": {"direction": "negative", "score": -1}},
               "rationale": "CPI 高于预期，通胀上行，权益估值承压"},
        actor="a", action="submit",
    )
    service.save_annotation(
        event_id=eid,
        label={"asset_directions": {"equity": {"direction": "negative", "score": -1}},
               "rationale": "CPI 高于预期，通胀上行，权益估值承压"},
        actor="r", action="confirm",
    )
    run = service.train(actor="r")
    assert run["sample_count"] == 1
    assert any("低于最小训练样本数" in w for w in run["warnings"])


# ------------------------------------------------------------------ 历史审计
def test_history_records_audit(service):
    eid = _event_id(service._calendar, "中国12月CPI数据")
    ann = service.save_annotation(
        event_id=eid, label={"event_type": "economic_data"},
        actor="u", action="save",
    )
    history = service._repo.list_history(eid)
    assert len(history) >= 1
    assert history[0]["action"] == "save"
    assert history[0]["actor"] == "u"


# ------------------------------------------------------------------ period 提取
def test_extract_period():
    assert extract_period("中国12月CPI数据") == "12月"
    assert extract_period("2024年1月CPI") == "2024年1月"
    assert extract_period("无时期指标") is None
