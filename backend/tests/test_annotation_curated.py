# -*- coding: utf-8 -*-
"""精选资讯采样测试：类型均衡、穿插排布、顺序稳定、已标注排除、刷新接口。"""
from __future__ import annotations

import csv
from collections import Counter
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.annotation.repository import AnnotationRepository
from app.annotation.service import NEWS_CATEGORIES
from app.main import create_app
from app.news_repository import NewsIndexRepository

CATEGORY_TITLE_TEMPLATES = {
    "compliance": "样本{n}公司收到监管警示函并被立案调查",
    "policy": "证监会发布样本{n}行业新规征求意见稿",
    "ma": "样本{n}集团完成收购星海科技股权",
    "hr": "样本{n}股份聘任张三为总经理",
    "market": "样本{n}控股融资余额增加88万元",
    "coop": "样本{n}科技与北斗集团签署战略合作协议",
    "product": "样本{n}电器发布新一代净水新品",
    "tech": "样本{n}微电子研发芯片封装技术取得突破",
    "financing": "样本{n}生物完成定增募资12亿元",
    "sector": "样本{n}材料扩产锂电产能缓解供需",
}


@pytest.fixture
def curated_env(tmp_path, monkeypatch):
    news_csv = tmp_path / "news.csv"
    news_db = tmp_path / "news.db"
    rows = []
    index = 0
    for key, _label, _kw in NEWS_CATEGORIES:
        for _ in range(12):
            index += 1
            rows.append([
                f"n-{index:04d}",
                CATEGORY_TITLE_TEMPLATES[key].format(n=f"{index:03d}"),
                "真实测试正文",
                "测试来源",
                "", "", "[]", "", "", f"2026-10-{(index % 13) + 1:02d}",
            ])
    with news_csv.open("w", encoding="utf-8", newline="") as handle:
        csv.writer(handle).writerows(rows)
    NewsIndexRepository(news_csv, news_db)._build()

    settings = SimpleNamespace(
        market_db_path=tmp_path / "market.db",
        news_csv_path=news_csv,
        news_index_path=news_db,
        reports_db_path=tmp_path / "reports.db",
        futures_db_path=tmp_path / "futures.db",
        indicator_db_path=tmp_path / "indicator.db",
        calendar_db_path=tmp_path / "calendar.db",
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
        "client": TestClient(app),
        "repo": AnnotationRepository(tmp_path / "annotation.db"),
    }


def test_curated_sample_balanced_interleaved_and_stable(curated_env):
    client = curated_env["client"]
    repo = curated_env["repo"]

    # 预置一条已确认标注：该新闻不得再进入精选集
    repo.upsert_annotation(
        event_id="news:n-0001",
        expected_version=None,
        data={"status": "confirmed", "event_type": "other", "spec_version": "v2",
              "ingested_at": "2026-12-15T00:00:00"},
        actor="bob", action="confirm",
    )

    first = client.get(
        "/api/v1/macro-annotation/events",
        params={"source_type": "news", "curated": "true", "limit": 500},
    )
    assert first.status_code == 200
    payload = first.json()
    assert payload["total"] == 100

    items = payload["items"]
    labels = [item["category_label"] for item in items]
    distribution = Counter(labels)
    assert len(distribution) == 10
    assert all(count == 10 for count in distribution.values())

    # 穿插排布：相邻两条类型不同
    assert all(labels[i] != labels[i + 1] for i in range(len(labels) - 1))

    # 已标注的新闻被排除
    assert "news:n-0001" not in {item["event_id"] for item in items}

    # 列表字段带类型标签；正文只在详情加载
    sample_item = items[0]
    assert sample_item["source_type"] == "news"
    valid_keys = {key for key, _label, _kw in NEWS_CATEGORIES}
    assert sample_item["category"] in valid_keys
    assert sample_item["indicator_name"]

    # 精选条目打开详情能取到真实标题与正文
    detail = client.get(
        f"/api/v1/macro-annotation/events/{items[0]['event_id']}"
    ).json()
    assert detail["event"]["raw_title"] == items[0]["indicator_name"]
    assert detail["event"]["raw_content"] == "真实测试正文"

    # 稳定性：再次请求顺序与内容一致
    second = client.get(
        "/api/v1/macro-annotation/events",
        params={"source_type": "news", "curated": "true", "limit": 500},
    ).json()
    assert [i["event_id"] for i in second["items"]] == [i["event_id"] for i in items]


def test_refresh_news_sample_regenerates(curated_env):
    client = curated_env["client"]

    response = client.post("/api/v1/macro-annotation/news-sample/refresh")
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 100
    assert len(payload["distribution"]) == 10
    assert all(count == 10 for count in payload["distribution"].values())

    listing = client.get(
        "/api/v1/macro-annotation/events",
        params={"source_type": "news", "curated": "true", "limit": 500},
    ).json()
    assert listing["total"] == 100
