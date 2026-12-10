"""state.db 测试：原子领取任务、失败重试、状态覆盖与预警幂等。"""
from __future__ import annotations

from app.pipeline.store import (
    TASK_FAILED,
    TASK_PENDING,
    TASK_RUNNING,
    TASK_SUCCEEDED,
    PipelineStore,
)


def _store(tmp_path) -> PipelineStore:
    store = PipelineStore(tmp_path / "state.db")
    store.init_schema()
    return store


def test_enqueue_and_claim(tmp_path):
    store = _store(tmp_path)
    task = store.enqueue_task("replay", {"bars": 30}, max_attempts=2)
    assert task["status"] == TASK_PENDING
    assert task["params"] == {"bars": 30}

    claimed = store.claim_next_task("worker-a")
    assert claimed is not None
    assert claimed["id"] == task["id"]
    assert claimed["status"] == TASK_RUNNING
    assert claimed["attempts"] == 1
    assert claimed["worker"] == "worker-a"
    # 已被领取，第二次领取为空
    assert store.claim_next_task("worker-b") is None


def test_complete_task(tmp_path):
    store = _store(tmp_path)
    task = store.enqueue_task("replay")
    store.claim_next_task("worker")
    store.complete_task(task["id"], {"bars_processed": 120})
    finished = store.get_task(task["id"])
    assert finished is not None
    assert finished["status"] == TASK_SUCCEEDED
    assert finished["result"] == {"bars_processed": 120}
    assert finished["finished_at"]


def test_fail_task_retries_then_fails(tmp_path):
    store = _store(tmp_path)
    task = store.enqueue_task("replay", max_attempts=2)
    store.claim_next_task("worker")
    assert store.fail_task(task["id"], "boom", retryable=True) == TASK_PENDING

    claimed = store.claim_next_task("worker")
    assert claimed is not None and claimed["attempts"] == 2
    assert store.fail_task(task["id"], "boom again", retryable=True) == TASK_FAILED
    final = store.get_task(task["id"])
    assert final is not None
    assert final["status"] == TASK_FAILED
    assert final["error"] == "boom again"


def test_fail_task_non_retryable(tmp_path):
    store = _store(tmp_path)
    task = store.enqueue_task("replay", max_attempts=3)
    store.claim_next_task("worker")
    assert store.fail_task(task["id"], "no data", retryable=False) == TASK_FAILED


def test_state_upsert_and_history(tmp_path):
    store = _store(tmp_path)
    store.save_state(
        {
            "trade_date": "2026-04-29",
            "label": "range_low_vol",
            "trend": "range",
            "vol_bucket": "low",
            "confidence": 0.67,
            "breadth_20": 0.5,
            "details": {"votes": {"range_low_vol": 4}},
        }
    )
    store.save_state(
        {
            "trade_date": "2026-04-30",
            "label": "bear_high_vol",
            "trend": "bear",
            "vol_bucket": "high",
            "confidence": 0.83,
            "breadth_20": 0.1,
            "details": {"votes": {"bear_high_vol": 5}},
        }
    )
    # 同一交易日重复写入应覆盖而不是新增
    store.save_state(
        {
            "trade_date": "2026-04-30",
            "label": "bear_high_vol",
            "trend": "bear",
            "vol_bucket": "high",
            "confidence": 0.9,
            "breadth_20": 0.1,
            "details": {"votes": {"bear_high_vol": 5}},
        }
    )

    latest = store.latest_state()
    assert latest is not None
    assert latest["trade_date"] == "2026-04-30"
    assert latest["confidence"] == 0.9
    assert latest["details"]["votes"] == {"bear_high_vol": 5}

    history = store.state_history(limit=10)
    assert [item["trade_date"] for item in history] == ["2026-04-30", "2026-04-29"]

    before = store.state_before("2026-04-30")
    assert before is not None and before["label"] == "range_low_vol"
    assert store.state_before("2026-04-29") is None

    # 状态切换基准取最近一个非 mixed 状态
    store.save_state(
        {
            "trade_date": "2026-05-01",
            "label": "mixed",
            "trend": "mixed",
            "vol_bucket": "mixed",
            "confidence": 0.5,
            "breadth_20": 0.5,
            "details": {},
        }
    )
    stable = store.last_stable_state_before("2026-05-02")
    assert stable is not None and stable["trade_date"] == "2026-04-30"


def test_alerts_are_idempotent(tmp_path):
    store = _store(tmp_path)
    alert = {
        "trade_date": "2026-04-30",
        "rule": "PRICE_MOVE",
        "level": "warning",
        "scope": "沪深300",
        "value": 0.031,
        "threshold": 0.03,
        "message": "沪深300 单日上涨 3.10%",
    }
    assert store.save_alerts([alert]) == 1
    assert store.save_alerts([alert]) == 0
    items = store.list_alerts(limit=10)
    assert len(items) == 1
    assert items[0]["scope"] == "沪深300"
    assert store.count_alerts() == 1
    assert store.list_alerts(limit=10, level="high") == []
    assert store.list_alerts(limit=10, trade_date="2026-04-29") == []


def test_save_bar_writes_state_and_alerts_in_one_transaction(tmp_path):
    store = _store(tmp_path)
    snapshot = {
        "trade_date": "2026-04-30",
        "label": "bull_mid_vol",
        "trend": "bull",
        "vol_bucket": "mid",
        "confidence": 0.8,
        "breadth_20": 0.8,
        "details": {"votes": {"trend": {"bull": 8}}},
    }
    alerts = [
        {
            "trade_date": "2026-04-30",
            "rule": "PRICE_MOVE",
            "level": "warning",
            "scope": "沪深300",
            "value": 0.031,
            "threshold": 0.03,
            "message": "沪深300 单日上涨 3.10%",
        },
        {
            "trade_date": "2026-04-30",
            "rule": "STATE_SHIFT",
            "level": "high",
            "scope": "MARKET",
            "value": 119.0,
            "threshold": 0.0,
            "message": "市场状态切换",
        },
    ]
    assert store.save_bar(snapshot, alerts, task_id=7) == 2
    state = store.latest_state()
    assert state is not None
    assert state["label"] == "bull_mid_vol"
    assert state["task_id"] == 7
    assert store.count_alerts() == 2
    # 重复写入同一根 bar：状态覆盖、预警去重
    assert store.save_bar(snapshot, alerts, task_id=8) == 0
    assert store.count_alerts() == 2
    assert store.latest_state()["task_id"] == 8


def test_alert_filters_bounds_and_summary(tmp_path):
    store = _store(tmp_path)
    store.save_alerts(
        [
            {
                "trade_date": "2026-04-20",
                "rule": "PRICE_MOVE",
                "level": "warning",
                "scope": "沪深300",
                "value": 0.031,
                "threshold": 0.03,
                "message": "a",
            },
            {
                "trade_date": "2026-04-20",
                "rule": "VOL_SPIKE",
                "level": "high",
                "scope": "沪深300",
                "value": 95.0,
                "threshold": 90.0,
                "message": "b",
            },
            {
                "trade_date": "2026-04-21",
                "rule": "PRICE_MOVE",
                "level": "high",
                "scope": "中证500",
                "value": -0.052,
                "threshold": 0.05,
                "message": "c",
            },
        ]
    )
    store.save_state(
        {
            "trade_date": "2026-04-22",
            "label": "bull_mid_vol",
            "trend": "bull",
            "vol_bucket": "mid",
            "confidence": 0.8,
            "breadth_20": 0.8,
            "details": {},
        }
    )

    assert store.count_alerts() == 3
    assert store.count_alerts(level="high") == 2
    assert store.count_alerts(asset="沪深300") == 2
    assert store.count_alerts(start_date="2026-04-21") == 1
    assert [item["scope"] for item in store.list_alerts(limit=10, asset="沪深300")] == [
        "沪深300",
        "沪深300",
    ]
    assert store.list_alerts(limit=10, order="risk")[0]["level"] == "high"
    assert len(store.list_alerts(limit=1, offset=2)) == 1

    assert store.alert_bounds() == {"min_date": "2026-04-20", "max_date": "2026-04-22"}
    assert store.trading_dates() == ["2026-04-22"]

    summary = store.alert_summary(start_date="2026-04-20", end_date="2026-04-21")
    assert summary["total"] == 3
    assert summary["high"] == 2
    assert summary["warning"] == 1
    assert summary["assets"] == 2
    assert summary["days"] == 2
    assert summary["by_rule"] == {"PRICE_MOVE": 2, "VOL_SPIKE": 1}
    assert summary["peak_count"] == 2
    assert summary["asset_names"] == ["中证500", "沪深300"]
    # 04-20 之前没有数据，前区间不可作为可靠基准
    assert summary["previous_total"] is None


def test_task_list_ordering(tmp_path):
    store = _store(tmp_path)
    first = store.enqueue_task("replay")
    second = store.enqueue_task("replay")
    items = store.list_tasks(limit=10)
    assert [item["id"] for item in items] == [second["id"], first["id"]]
