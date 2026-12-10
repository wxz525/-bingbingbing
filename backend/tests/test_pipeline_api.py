"""流水线 API 测试：任务提交/查询、状态与预警、演示数据与错误契约。"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.errors import register_exception_handlers
from app.pipeline.api import pipeline_router
from app.pipeline.demo import DEMO_ASSETS, seed_demo_data
from app.pipeline.store import TASK_SUCCEEDED, PipelineStore
from app.pipeline.worker import PipelineWorker

BASE = "/api/v1/pipeline"


def _client(tmp_path: Path, *, with_data: bool = True) -> tuple[TestClient, PipelineStore, Path]:
    market_db = tmp_path / "market.db"
    if with_data:
        seed_demo_data(market_db, days=400)
    store = PipelineStore(tmp_path / "state.db")
    store.init_schema()
    application = FastAPI()
    application.state.settings = SimpleNamespace(
        market_db_path=market_db,
        pipeline_core_asset_list=list(DEMO_ASSETS),
        pipeline_max_attempts=2,
    )
    application.state.pipeline_store = store
    application.state.pipeline_worker = None
    application.include_router(pipeline_router)
    register_exception_handlers(application)
    return TestClient(application), store, market_db


def test_submit_and_query_task(tmp_path):
    client, _, _ = _client(tmp_path)
    response = client.post(BASE + "/tasks", json={"assets": list(DEMO_ASSETS), "bars": 60})
    assert response.status_code == 202
    payload = response.json()
    assert payload["status"] == "pending"
    assert payload["params"]["bars"] == 60
    assert payload["attempts"] == 0
    assert payload["result"] is None

    task_id = payload["id"]
    detail = client.get(f"{BASE}/tasks/{task_id}")
    assert detail.status_code == 200
    assert detail.json()["id"] == task_id

    listing = client.get(BASE + "/tasks", params={"limit": 5})
    assert listing.status_code == 200
    assert [item["id"] for item in listing.json()["items"]] == [task_id]


def test_task_not_found(tmp_path):
    client, _, _ = _client(tmp_path)
    response = client.get(BASE + "/tasks/999")
    assert response.status_code == 404
    assert response.json()["code"] == "PIPELINE_TASK_NOT_FOUND"


def test_empty_state_and_alerts(tmp_path):
    client, _, _ = _client(tmp_path)
    state = client.get(BASE + "/state/latest")
    assert state.status_code == 404
    assert state.json()["code"] == "PIPELINE_STATE_NOT_FOUND"

    alerts = client.get(BASE + "/alerts")
    assert alerts.status_code == 200
    body = alerts.json()
    assert body["items"] == []
    assert body["total"] == 0
    assert body["filtered_total"] == 0
    assert body["offset"] == 0
    assert body["summary"]["high"] == 0
    assert body["summary"]["warning"] == 0
    assert body["summary"]["assets"] == 0
    assert body["summary"]["days"] == 0
    assert body["summary"]["previous_total"] is None
    assert body["range"] == {
        "min_date": None,
        "max_date": None,
        "latest_date": None,
        "assets": [],
        "trading_dates": [],
    }

    states = client.get(BASE + "/states")
    assert states.status_code == 200
    assert states.json()["items"] == []


def test_unknown_asset_rejected(tmp_path):
    client, _, _ = _client(tmp_path)
    response = client.post(BASE + "/tasks", json={"assets": ["不存在的资产"], "bars": 30})
    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "PIPELINE_UNKNOWN_ASSET"
    assert "不存在的资产" in body["field_errors"]["assets"]


def test_invalid_bars_rejected(tmp_path):
    client, _, _ = _client(tmp_path)
    response = client.post(BASE + "/tasks", json={"bars": 1})
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert "bars" in response.json()["field_errors"]


def test_full_flow_persists_state_and_alerts(tmp_path):
    client, store, market_db = _client(tmp_path)
    submitted = client.post(BASE + "/tasks", json={"bars": 120}).json()

    worker = PipelineWorker(store, market_db, core_assets=DEMO_ASSETS, poll_seconds=0.05)
    claimed = store.claim_next_task("test-worker")
    assert claimed is not None
    result = worker.run_task(claimed)
    assert result is not None
    assert result["alerts_created"] > 0

    task = client.get(f"{BASE}/tasks/{submitted['id']}").json()
    assert task["status"] == TASK_SUCCEEDED
    assert task["result"]["alerts_created"] == result["alerts_created"]
    assert task["result"]["per_bar_ms"]["p50"] > 0

    state = client.get(BASE + "/state/latest").json()
    assert state["trade_date"] == result["end_date"]
    assert state["label"] == result["latest_state"]["label"]
    assert len(state["details"]["assets"]) == len(DEMO_ASSETS)
    assert state["details"]["votes"]["trend"]

    alerts = client.get(BASE + "/alerts", params={"limit": 500}).json()
    assert alerts["total"] == len(alerts["items"])
    assert alerts["total"] > 0
    assert {item["rule"] for item in alerts["items"]} <= {
        "PRICE_MOVE",
        "VOL_SPIKE",
        "DRAWDOWN",
        "STATE_SHIFT",
    }

    high = client.get(BASE + "/alerts", params={"level": "high", "limit": 10}).json()
    assert all(item["level"] == "high" for item in high["items"])

    history = client.get(BASE + "/states", params={"limit": 500}).json()["items"]
    assert len(history) == 120
    assert history[0]["trade_date"] > history[-1]["trade_date"]


def test_alert_filters_summary_and_range(tmp_path):
    client, store, _ = _client(tmp_path)
    store.save_alerts(
        [
            _alert("2026-04-20", "PRICE_MOVE", "warning", "沪深300", 0.031, 0.03),
            _alert("2026-04-20", "VOL_SPIKE", "high", "沪深300", 95.0, 90.0),
            _alert("2026-04-21", "PRICE_MOVE", "high", "中证500", -0.052, 0.05),
            _alert("2026-04-21", "STATE_SHIFT", "warning", "MARKET", 119.0, 0.0),
            _alert("2026-04-22", "DRAWDOWN", "high", "中证500", -0.21, -0.2),
        ]
    )
    store.save_state(
        {
            "trade_date": "2026-04-21",
            "label": "bull_mid_vol",
            "trend": "bull",
            "vol_bucket": "mid",
            "confidence": 0.8,
            "breadth_20": 0.8,
            "details": {},
        }
    )
    store.save_state(
        {
            "trade_date": "2026-04-22",
            "label": "bull_mid_vol",
            "trend": "bull",
            "vol_bucket": "mid",
            "confidence": 0.9,
            "breadth_20": 0.9,
            "details": {},
        }
    )

    body = client.get(
        BASE + "/alerts", params={"start_date": "2026-04-20", "end_date": "2026-04-21"}
    ).json()
    assert body["total"] == 5
    assert body["filtered_total"] == 4
    assert len(body["items"]) == 4
    assert body["summary"]["high"] == 2
    assert body["summary"]["warning"] == 2
    assert body["summary"]["assets"] == 2
    assert body["summary"]["days"] == 2
    assert body["summary"]["by_rule"] == {
        "PRICE_MOVE": 2,
        "VOL_SPIKE": 1,
        "STATE_SHIFT": 1,
    }
    assert [item["asset"] for item in body["summary"]["top_assets"]][:2] == ["沪深300", "中证500"]
    assert body["summary"]["peak_count"] == 2
    # 前一等长区间（04-18~04-19）早于库内最早日期 04-20，不虚报基准
    assert body["summary"]["previous_total"] is None
    assert body["range"]["min_date"] == "2026-04-20"
    assert body["range"]["max_date"] == "2026-04-22"
    assert body["range"]["latest_date"] == "2026-04-22"
    assert body["range"]["assets"] == ["中证500", "沪深300"]
    assert body["range"]["trading_dates"] == ["2026-04-22", "2026-04-21"]

    one_day = client.get(BASE + "/alerts", params={"trade_date": "2026-04-21"}).json()
    assert one_day["filtered_total"] == 2
    assert one_day["summary"]["days"] == 1
    # 单日回顾的前一区间为 04-20，库内有可靠基准
    assert one_day["summary"]["previous_total"] == 2

    asset = client.get(BASE + "/alerts", params={"asset": "中证500"}).json()
    assert asset["filtered_total"] == 2
    assert {item["scope"] for item in asset["items"]} == {"中证500"}
    assert asset["range"]["assets"] == ["中证500", "沪深300"]

    high = client.get(BASE + "/alerts", params={"level": "high"}).json()
    assert high["filtered_total"] == 3
    assert all(item["level"] == "high" for item in high["items"])


def test_alert_pagination_and_risk_order(tmp_path):
    client, store, _ = _client(tmp_path)
    store.save_alerts(
        [
            _alert("2026-04-20", "PRICE_MOVE", "warning", "沪深300", 0.031, 0.03),
            _alert("2026-04-20", "VOL_SPIKE", "high", "沪深300", 95.0, 90.0),
            _alert("2026-04-21", "PRICE_MOVE", "high", "中证500", -0.052, 0.05),
        ]
    )
    first_page = client.get(BASE + "/alerts", params={"limit": 2, "order": "risk"}).json()
    assert first_page["filtered_total"] == 3
    assert len(first_page["items"]) == 2
    assert first_page["items"][0]["level"] == "high"
    assert first_page["items"][1]["level"] == "high"

    second_page = client.get(
        BASE + "/alerts", params={"limit": 2, "offset": 2, "order": "risk"}
    ).json()
    assert len(second_page["items"]) == 1
    assert second_page["offset"] == 2


def test_alert_invalid_date_range_rejected(tmp_path):
    client, _, _ = _client(tmp_path)
    reversed_range = client.get(
        BASE + "/alerts", params={"start_date": "2026-04-22", "end_date": "2026-04-20"}
    )
    assert reversed_range.status_code == 400
    assert reversed_range.json()["code"] == "PIPELINE_INVALID_DATE_RANGE"
    assert "start_date" in reversed_range.json()["field_errors"]

    calendar_invalid = client.get(BASE + "/alerts", params={"start_date": "2026-02-31"})
    assert calendar_invalid.status_code == 400
    assert calendar_invalid.json()["code"] == "PIPELINE_INVALID_DATE_RANGE"

    too_large = client.get(
        BASE + "/alerts", params={"start_date": "2000-01-01", "end_date": "2026-01-01"}
    )
    assert too_large.status_code == 400
    assert too_large.json()["code"] == "PIPELINE_RANGE_TOO_LARGE"


def _alert(
    trade_date: str,
    rule: str,
    level: str,
    scope: str,
    value: float,
    threshold: float,
) -> dict[str, object]:
    return {
        "trade_date": trade_date,
        "rule": rule,
        "level": level,
        "scope": scope,
        "value": value,
        "threshold": threshold,
        "message": f"{scope} {rule} {trade_date}",
    }


def test_demo_seed_and_purge(tmp_path):
    client, _, market_db = _client(tmp_path, with_data=False)
    seeded = client.post(BASE + "/demo/seed", params={"days": 260})
    assert seeded.status_code == 200
    summary = seeded.json()
    assert summary["rows"] == 260 * len(DEMO_ASSETS)
    assert summary["assets"] == list(DEMO_ASSETS)
    assert summary["start_date"] < summary["end_date"]

    # 重复生成应覆盖而不是累加
    again = client.post(BASE + "/demo/seed", params={"days": 260})
    assert again.status_code == 200
    assert again.json()["rows"] == summary["rows"]

    purged = client.delete(BASE + "/demo")
    assert purged.status_code == 200
    assert purged.json() == {"assets": len(DEMO_ASSETS), "rows": summary["rows"]}

    with pytest.raises(Exception):
        from app.pipeline.source import load_asset_bars

        load_asset_bars(market_db, list(DEMO_ASSETS), limit=10)
