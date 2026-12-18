"""端到端：事件导入 → 人工保存 → 提交 → 复核确认 → 训练只读取已确认标签。"""
from __future__ import annotations

from types import SimpleNamespace

import csv
import sqlite3
import pytest
from fastapi.testclient import TestClient

from app.annotation.repository import AnnotationRepository
from app.calendar_repository import CalendarRepository
from app.main import create_app
from app.news_repository import NewsIndexRepository, SummaryRepository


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


@pytest.fixture
def env(tmp_path, monkeypatch):
    calendar_db = tmp_path / "calendar.db"
    calendar = CalendarRepository(calendar_db)
    calendar.init_schema()
    calendar.import_rows([
        {
            "IndicatorName": "中国12月CPI数据",
            "OccurDate": "2024-01-02 00:00:00",
            "OccurTime": "09:00",
            "HomeCountry": 601,
            "IndicatorFormer": "3.0",
            "IndicatorForecast": "3.0",
            "IndicatorFact": "3.5",
        },
        {
            "IndicatorName": "中国12月PMI数据",
            "OccurDate": "2024-01-04 00:00:00",
            "OccurTime": "09:00",
            "HomeCountry": 601,
            "IndicatorFormer": "50.0",
            "IndicatorForecast": "50.1",
            "IndicatorFact": "50.3",
        },
    ])

    news_csv = tmp_path / "news.csv"
    news_db = tmp_path / "news.db"
    with news_csv.open("w", encoding="utf-8", newline="") as handle:
        csv.writer(handle).writerow([
            "news-1", "央行发布货币政策报告", "新闻正文：央行强调保持流动性合理充裕。",
            "宏观新闻来源", "", "", "[]", "", "", "2024-01-03",
        ])
    NewsIndexRepository(news_csv, news_db)._build()

    reports_db = tmp_path / "reports.db"
    reports = SummaryRepository(reports_db)
    reports.init_schema()
    with sqlite3.connect(reports_db) as conn:
        conn.execute(
            "INSERT INTO research_reports "
            "(name, relative_path, title, report_date, institution, content, content_hash) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("report-1", "report-1.md", "全球资金流周报", "2024-01-04", "机构A",
             "资金流正文：海外资金回流新兴市场。", "hash-1"),
        )

    settings = SimpleNamespace(
        market_db_path=tmp_path / "market.db",
        news_csv_path=news_csv,
        news_index_path=news_db,
        reports_db_path=reports_db,
        futures_db_path=tmp_path / "futures.db",
        indicator_db_path=tmp_path / "indicator.db",
        calendar_db_path=calendar_db,
        annotation_db_path=tmp_path / "annotation.db",
        twitter_db_path=tmp_path / "twitter.db",
        wechat_db_path=tmp_path / "wechat.db",
        state_db_path=tmp_path / "state.db",
        pipeline_enabled=False,
        cors_origins=["http://localhost:5173"],
        internal_annotation_enabled=True,
        auth_enabled=False,
    )
    monkeypatch.setattr("app.main.get_settings", lambda: settings)
    app = create_app()
    return {
        "app": app,
        "client": TestClient(app),
        "repo": AnnotationRepository(tmp_path / "annotation.db"),
        "calendar": calendar,
    }


def _event_id(calendar, name):
    for row in calendar.query_events(limit=50):
        if row["indicator_name"] == name:
            return row["event_id"]
    raise AssertionError(name)


def test_annotation_flows_into_training_dataset(env):
    client = env["client"]
    calendar = env["calendar"]
    repo = env["repo"]

    cpi_id = _event_id(calendar, "中国12月CPI数据")
    pmi_id = _event_id(calendar, "中国12月PMI数据")

    # 1. 事件列表来自真实日历数据
    events = client.get("/api/v1/macro-annotation/events").json()
    assert events["total"] == 2
    listed = {item["event_id"]: item for item in events["items"]}
    assert listed[cpi_id]["indicator_fact"] == 3.5
    assert listed[cpi_id]["annotation_status"] == "draft"
    assert listed[cpi_id]["has_label"] is False

    # 2. 草稿保存
    saved = client.put(
        f"/api/v1/macro-annotation/events/{cpi_id}/annotation",
        json={"label": LABEL, "action": "save"},
    )
    assert saved.status_code == 200
    assert saved.json()["status"] == "draft"
    draft_version = saved.json()["version"]

    # 3. 提交复核
    submitted = client.put(
        f"/api/v1/macro-annotation/events/{cpi_id}/annotation",
        json={"label": LABEL, "action": "submit", "expected_version": draft_version},
    )
    assert submitted.status_code == 200
    assert submitted.json()["status"] == "submitted"

    # 4. 复核确认
    confirmed = client.post(
        f"/api/v1/macro-annotation/events/{cpi_id}/review",
        json={"label": LABEL, "action": "confirm",
              "expected_version": submitted.json()["version"], "note": "复核通过，纳入训练集"},
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "confirmed"
    assert confirmed.json()["reviewer"] == "anonymous"

    # 5. 另一条事件只存草稿，不应进入训练集
    client.put(
        f"/api/v1/macro-annotation/events/{pmi_id}/annotation",
        json={"label": {**LABEL, "event_type": "economic_data"}, "action": "save"},
    )

    # 6. 关闭页面/刷新后仍可读到标签与历史（数据在后端持久化）
    detail = client.get(f"/api/v1/macro-annotation/events/{cpi_id}").json()
    assert detail["annotation"]["status"] == "confirmed"
    assert detail["annotation"]["macro_meaning"] == ["inflation_up", "tightening"]
    actions = [item["action"] for item in detail["history"]]
    assert "save" in actions and "submit" in actions and "confirm" in actions
    assert any(
        item["actor"] == "anonymous" and item["note"]
        for item in detail["history"] if item["action"] == "confirm"
    )
    # 事件原始字段与时间口径来自真实数据
    assert detail["event"]["indicator_name"] == "中国12月CPI数据"
    assert detail["event"]["period"] == "12月"
    assert detail["event"]["release_at"] == "2024-01-02T09:00:00"
    assert detail["event"]["event_at"] is None

    # 7. 统计：仅 1 条已确认
    stats = client.get("/api/v1/macro-annotation/stats").json()
    assert stats["confirmed_count"] == 1
    assert stats["submitted_count"] == 0
    assert stats["total"] == 2

    # 8. 训练只读取已确认标签
    run = client.post("/api/v1/macro-annotation/models/train").json()
    assert run["sample_count"] == 1
    confirmed_ids = {item["event_id"] for item in repo.list_confirmed_annotations()}
    assert confirmed_ids == {cpi_id}
    assert run["is_active"] is False  # 训练完成不会自动启用

    # 目标里能看到的训练样本数也不超过已确认数
    targets = run["targets"]
    assert targets["event_type"]["train_samples"] <= 1
    assert targets["direction:equity"]["train_samples"] <= 1

    # 9. 草稿事件仍然只是草稿
    pmi_detail = client.get(f"/api/v1/macro-annotation/events/{pmi_id}").json()
    assert pmi_detail["annotation"]["status"] == "draft"


def test_confirmed_label_not_overwritten_by_suggestion(env):
    client = env["client"]
    calendar = env["calendar"]
    cpi_id = _event_id(calendar, "中国12月CPI数据")

    saved = client.put(
        f"/api/v1/macro-annotation/events/{cpi_id}/annotation",
        json={"label": LABEL, "action": "submit"},
    )
    client.post(
        f"/api/v1/macro-annotation/events/{cpi_id}/review",
        json={"label": LABEL, "action": "confirm",
              "expected_version": saved.json()["version"], "note": "通过"},
    )
    # 规则建议
    suggestion = client.post(f"/api/v1/macro-annotation/events/{cpi_id}/suggest")
    assert suggestion.status_code == 200
    assert suggestion.json()["source"] == "rule"

    detail = client.get(f"/api/v1/macro-annotation/events/{cpi_id}").json()
    assert detail["annotation"]["status"] == "confirmed"
    assert detail["annotation"]["macro_meaning"] == LABEL["macro_meaning"]
    assert detail["annotation"]["asset_directions"]["equity"]["direction"] == "negative"
    assert any(pred["source"] == "rule" for pred in detail["predictions"])


def test_news_and_report_originals_are_annotatable_and_trainable(env):
    client = env["client"]

    news_list = client.get(
        "/api/v1/macro-annotation/events", params={"source_type": "news", "limit": 100}
    )
    assert news_list.status_code == 200
    assert news_list.json()["total"] == 1
    assert news_list.json()["items"][0]["indicator_name"] == "央行发布货币政策报告"
    assert news_list.json()["items"][0]["source"] == "宏观新闻来源"

    news_detail = client.get("/api/v1/macro-annotation/events/news:news-1").json()
    assert news_detail["event"]["raw_title"] == "央行发布货币政策报告"
    assert news_detail["event"]["raw_content"] == "新闻正文：央行强调保持流动性合理充裕。"

    saved = client.put(
        "/api/v1/macro-annotation/events/news:news-1/annotation",
        json={"label": LABEL, "action": "save"},
    )
    assert saved.status_code == 200
    submitted = client.put(
        "/api/v1/macro-annotation/events/news:news-1/annotation",
        json={"label": LABEL, "action": "submit", "expected_version": saved.json()["version"]},
    )
    confirmed = client.post(
        "/api/v1/macro-annotation/events/news:news-1/review",
        json={"label": LABEL, "action": "confirm",
              "expected_version": submitted.json()["version"], "note": "新闻原文复核通过"},
    )
    assert confirmed.status_code == 200
    samples = env["app"].state.annotation_service._training_samples()
    assert len(samples) == 1
    assert samples[0]["event_id"] == "news:news-1"
    assert samples[0]["indicator_name"] == "央行发布货币政策报告"
    assert samples[0]["fact_raw"] == "新闻正文：央行强调保持流动性合理充裕。"

    report_list = client.get(
        "/api/v1/macro-annotation/events", params={"source_type": "summary", "limit": 100}
    ).json()
    assert report_list["total"] == 1
    assert report_list["items"][0]["indicator_name"] == "全球资金流周报"
    assert report_list["items"][0]["source"] == "机构A"
    report_detail = client.get("/api/v1/macro-annotation/events/summary:report-1").json()
    assert report_detail["event"]["raw_title"] == "全球资金流周报"
    assert report_detail["event"]["raw_content"] == "资金流正文：海外资金回流新兴市场。"
