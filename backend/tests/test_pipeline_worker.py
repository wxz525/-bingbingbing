"""流水线端到端测试：演示行情 → 回放任务 → 状态/预警落库。"""
from __future__ import annotations

import sqlite3
import time

import pytest

from app.market_repository import MarketDataRepository
from app.pipeline.demo import DEMO_ASSETS, generate_series, purge_demo_data, seed_demo_data
from app.pipeline.source import load_asset_bars
from app.pipeline.store import TASK_FAILED, TASK_SUCCEEDED, PipelineStore
from app.pipeline.worker import PipelineWorker

REPLAY_PARAMS = {
    "assets": list(DEMO_ASSETS),
    "core_assets": list(DEMO_ASSETS),
    "bars": 120,
}


def _setup(tmp_path) -> tuple[object, PipelineStore, PipelineWorker]:
    market_db = tmp_path / "market.db"
    seed_demo_data(market_db, days=400)
    store = PipelineStore(tmp_path / "state.db")
    store.init_schema()
    worker = PipelineWorker(
        store, market_db, core_assets=DEMO_ASSETS, poll_seconds=0.05, live_interval_seconds=0
    )
    return market_db, store, worker


def _run(store: PipelineStore, worker: PipelineWorker, params: dict | None = None) -> tuple[dict, dict]:
    task = store.enqueue_task("replay", params or dict(REPLAY_PARAMS), max_attempts=2)
    claimed = store.claim_next_task("test-worker")
    assert claimed is not None
    result = worker.run_task(claimed)
    assert result is not None
    return task, result


def test_demo_series_is_deterministic():
    first = generate_series(DEMO_ASSETS[0], 300)
    assert first == generate_series(DEMO_ASSETS[0], 300)
    assert first != generate_series(DEMO_ASSETS[1], 300)
    assert len(first) == 300
    assert all(value > 0 for value in first)


def test_demo_assets_are_hidden_from_market_api_but_readable_by_pipeline(tmp_path):
    market_db, _, _ = _setup(tmp_path)
    repository = MarketDataRepository(market_db)
    listed = {item["name"] for item in repository.list_assets()}
    assert not any(name.startswith("DEMO-") for name in listed)
    assert repository.get_series(DEMO_ASSETS[0]) is None

    bars = load_asset_bars(market_db, list(DEMO_ASSETS), limit=50)
    assert set(bars) == set(DEMO_ASSETS)
    assert len(bars[DEMO_ASSETS[0]]) == 50


def test_replay_writes_states_and_alerts(tmp_path):
    _, store, worker = _setup(tmp_path)
    task, result = _run(store, worker)

    assert result["bars_processed"] == 120
    assert result["states_written"] == 120
    assert result["start_date"] < result["end_date"]
    assert set(result["assets"]) == set(DEMO_ASSETS)
    assert result["alerts_created"] > 0

    # 演示路径设计为能触发四类规则
    assert {"PRICE_MOVE", "DRAWDOWN", "STATE_SHIFT"} <= set(result["alert_rules"])
    assert result["alert_levels"].get("high", 0) > 0

    per_bar = result["per_bar_ms"]
    assert per_bar["p50"] > 0 and per_bar["p95"] >= per_bar["p50"] and per_bar["max"] >= per_bar["p95"]
    assert result["duration_ms"] > 0

    latest = store.latest_state()
    assert latest is not None
    assert latest["trade_date"] == result["end_date"]
    assert latest["label"] in {
        "bull_low_vol",
        "bull_mid_vol",
        "bull_high_vol",
        "range_low_vol",
        "range_mid_vol",
        "range_high_vol",
        "bear_low_vol",
        "bear_mid_vol",
        "bear_high_vol",
        "mixed",
    }
    assert len(latest["details"]["assets"]) == len(DEMO_ASSETS)
    assert len(store.state_history(limit=500)) == 120

    finished = store.get_task(task["id"])
    assert finished is not None
    assert finished["status"] == TASK_SUCCEEDED
    assert finished["result"]["alerts_created"] == result["alerts_created"]

    alerts = store.list_alerts(limit=500)
    assert alerts
    assert {item["rule"] for item in alerts} <= {"PRICE_MOVE", "VOL_SPIKE", "DRAWDOWN", "STATE_SHIFT"}


def test_replay_is_idempotent(tmp_path):
    _, store, worker = _setup(tmp_path)
    _, first = _run(store, worker)
    latest_first = store.latest_state()
    _, second = _run(store, worker)
    latest_second = store.latest_state()

    assert second["alerts_created"] == 0
    assert first["alerts_created"] > 0
    assert latest_first is not None and latest_second is not None
    assert latest_first["label"] == latest_second["label"]
    assert latest_first["confidence"] == latest_second["confidence"]
    assert len(store.state_history(limit=500)) == 120


def test_replay_fails_without_data(tmp_path):
    market_db = tmp_path / "market.db"
    seed_demo_data(market_db, days=400)
    store = PipelineStore(tmp_path / "state.db")
    store.init_schema()
    worker = PipelineWorker(store, market_db, core_assets=DEMO_ASSETS, poll_seconds=0.05)
    task = store.enqueue_task("replay", {"assets": ["不存在的资产"], "bars": 20}, max_attempts=1)
    claimed = store.claim_next_task("test-worker")
    assert claimed is not None
    assert worker.run_task(claimed) is None
    failed = store.get_task(task["id"])
    assert failed is not None
    assert failed["status"] == TASK_FAILED
    assert "均无数据" in str(failed["error"])


def test_live_evaluation_writes_latest_state(tmp_path):
    market_db, store, _ = _setup(tmp_path)
    worker = PipelineWorker(store, market_db, core_assets=DEMO_ASSETS, live_interval_seconds=30)

    first = worker.run_live_once()
    assert first is not None
    assert first["assets"] == len(DEMO_ASSETS)
    assert first["alerts_inserted"] == first["alerts_triggered"]
    assert first["alerts_inserted"] > 0
    latest = store.latest_state()
    assert latest is not None
    assert latest["trade_date"] == first["trade_date"]
    assert latest["details"]["signature"]
    assert latest["task_id"] is None
    alert_count = store.count_alerts()

    # 行情未变化：跳过，不重复写库
    assert worker.run_live_once() is None
    assert store.count_alerts() == alert_count

    # 行情变化后重新评估（模拟新数据到达）
    connection = sqlite3.connect(market_db)
    try:
        connection.execute(
            "UPDATE market_series SET value = value * 1.02 WHERE asset_name = ? AND trade_date = ?",
            (DEMO_ASSETS[0], first["trade_date"]),
        )
        connection.commit()
    finally:
        connection.close()
    again = worker.run_live_once()
    assert again is not None
    assert again["trade_date"] == first["trade_date"]


def test_background_worker_consumes_queue(tmp_path):
    _, store, worker = _setup(tmp_path)
    worker.start()
    try:
        task = store.enqueue_task("replay", dict(REPLAY_PARAMS))
        deadline = time.monotonic() + 20
        status = "pending"
        while time.monotonic() < deadline:
            current = store.get_task(task["id"])
            assert current is not None
            status = current["status"]
            if status in {TASK_SUCCEEDED, TASK_FAILED}:
                break
            time.sleep(0.05)
        assert status == TASK_SUCCEEDED
    finally:
        worker.stop()
    assert worker.running is False


def test_purge_demo_data(tmp_path):
    market_db, _, _ = _setup(tmp_path)
    summary = purge_demo_data(market_db)
    assert summary["assets"] == len(DEMO_ASSETS)
    assert summary["rows"] == 400 * len(DEMO_ASSETS)
    with pytest.raises(Exception):
        load_asset_bars(market_db, list(DEMO_ASSETS), limit=10)
