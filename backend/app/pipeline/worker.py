"""后台任务处理：领取任务 → 读取行情 → 逐日特征/状态/预警 → 写入 state.db。

单进程内用后台线程轮询任务表；多 uvicorn worker 时每个进程各起一个线程，
依靠 ``PipelineStore.claim_next_task`` 的原子领取保证任务不会被重复执行。
"""
from __future__ import annotations

import logging
import os
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any

from app.pipeline import regime
from app.pipeline.alerts import evaluate_asset_alerts, evaluate_state_shift
from app.pipeline.features import compute_asset_features, market_breadth
from app.pipeline.source import PipelineDataError, load_asset_bars, prices_until, union_dates
from app.pipeline.store import PipelineStore, utc_now

logger = logging.getLogger(__name__)

DEFAULT_CORE_ASSETS: tuple[str, ...] = (
    "沪深300",
    "中证500",
    "创业板指",
    "恒生指数",
    "标普500",
    "纳斯达克100",
    "COMEX黄金期货",
    "WTI原油",
    "美元指数DXY",
    "比特币BTC",
)
DEFAULT_BARS = 120
# 20 日波动窗口 + 120 个波动观测 + 缓冲：保证回放第一根 bar 就能算出 vol_pct_120
HISTORY_WARMUP_BARS = 200
SUPPORTED_TASK_TYPES = ("replay",)


def _percentile(sorted_values: list[float], quantile: float) -> float:
    if not sorted_values:
        return 0.0
    position = (len(sorted_values) - 1) * quantile
    lower = int(position)
    upper = min(lower + 1, len(sorted_values) - 1)
    weight = position - lower
    return sorted_values[lower] * (1 - weight) + sorted_values[upper] * weight


def _timing_summary(samples: list[float]) -> dict[str, float]:
    if not samples:
        return {"p50": 0.0, "p95": 0.0, "mean": 0.0, "max": 0.0, "total": 0.0}
    ordered = sorted(samples)
    return {
        "p50": round(_percentile(ordered, 0.5), 2),
        "p95": round(_percentile(ordered, 0.95), 2),
        "mean": round(sum(ordered) / len(ordered), 2),
        "max": round(ordered[-1], 2),
        "total": round(sum(ordered), 2),
    }


class PipelineWorker:
    def __init__(
        self,
        store: PipelineStore,
        market_db_path: Path | str,
        *,
        core_assets: tuple[str, ...] | list[str] | None = None,
        poll_seconds: float = 0.5,
        max_attempts: int = 3,
    ) -> None:
        self._store = store
        self._market_db_path = Path(market_db_path)
        self._core_assets = tuple(core_assets or DEFAULT_CORE_ASSETS)
        self._poll_seconds = max(0.05, float(poll_seconds))
        self._max_attempts = max(1, int(max_attempts))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._name = f"pid-{os.getpid()}"

    # ------------------------------------------------------------------ 生命周期
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="pipeline-worker", daemon=True)
        self._thread.start()
        logger.info("流水线 worker 已启动（%s，轮询 %.2fs）", self._name, self._poll_seconds)

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout)
        logger.info("流水线 worker 已停止（%s）", self._name)

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                processed = self._drain()
            except Exception:
                logger.exception("流水线 worker 轮询异常，%.1fs 后重试", self._poll_seconds)
                processed = 0
            if processed == 0:
                self._stop.wait(self._poll_seconds)

    def _drain(self) -> int:
        processed = 0
        while not self._stop.is_set():
            task = self._store.claim_next_task(self._name)
            if task is None:
                break
            self.run_task(task)
            processed += 1
        return processed

    # ------------------------------------------------------------------ 任务
    def run_task(self, task: dict[str, Any]) -> dict[str, Any] | None:
        task_id = int(task["id"])
        started = time.perf_counter()
        logger.info("开始处理任务 #%s：type=%s params=%s", task_id, task["task_type"], task.get("params"))
        try:
            result = self._dispatch(task)
        except PipelineDataError as exc:
            status = self._store.fail_task(task_id, str(exc), retryable=False)
            logger.error("任务 #%s 因数据不可用失败（%s）：%s", task_id, status, exc)
            return None
        except Exception as exc:
            status = self._store.fail_task(task_id, f"{type(exc).__name__}: {exc}", retryable=True)
            logger.exception("任务 #%s 处理失败，任务状态置为 %s", task_id, status)
            return None
        result["duration_ms"] = round((time.perf_counter() - started) * 1000, 2)
        result["finished_at"] = utc_now()
        self._store.complete_task(task_id, result)
        logger.info(
            "任务 #%s 完成：%d 根 bar，预警新增 %d 条，耗时 %.1f ms",
            task_id,
            result.get("bars_processed", 0),
            result.get("alerts_created", 0),
            result["duration_ms"],
        )
        return result

    def _dispatch(self, task: dict[str, Any]) -> dict[str, Any]:
        task_type = str(task.get("task_type", ""))
        if task_type == "replay":
            return self.run_replay(task)
        raise ValueError(f"不支持的任务类型：{task_type}（支持 {', '.join(SUPPORTED_TASK_TYPES)}）")

    def run_replay(self, task: dict[str, Any]) -> dict[str, Any]:
        params = task.get("params") or {}
        task_id = int(task["id"])
        assets = [str(name) for name in (params.get("assets") or self._core_assets)]
        core_assets = [str(name) for name in (params.get("core_assets") or self._core_assets)]
        bars = max(5, min(1000, int(params.get("bars") or DEFAULT_BARS)))
        history = max(bars + HISTORY_WARMUP_BARS, 260)
        logger.info("回放任务 #%s：%d 个资产 × 最近 %d 根 bar（读取历史 %d 根）", task_id, len(assets), bars, history)

        loaded = load_asset_bars(self._market_db_path, assets, limit=history)
        dates = union_dates(loaded)[-bars:]
        if not dates:
            raise PipelineDataError("行情库中没有任何可用交易日")
        missing_core = [name for name in core_assets if name not in loaded]
        if missing_core:
            logger.warning("核心资产缺少行情，状态投票将忽略：%s", missing_core)

        previous = self._store.last_stable_state_before(dates[0])
        previous_label = previous["label"] if previous else None
        last_fired: dict[str, int] = {}
        timings: list[float] = []
        rule_counter: Counter[str] = Counter()
        level_counter: Counter[str] = Counter()
        alert_counter: Counter[str] = Counter()
        alerts_created = 0

        for index, trade_date in enumerate(dates):
            bar_started = time.perf_counter()
            prices = {name: prices_until(item, trade_date) for name, item in loaded.items()}
            features_by_asset = {
                name: compute_asset_features(values)
                for name, values in prices.items()
                if len(values) >= 21
            }
            state_by_asset: dict[str, dict[str, Any]] = {}
            bar_alerts: list[dict[str, Any]] = []
            for name, features in features_by_asset.items():
                state = regime.asset_state(features)
                if state is None:
                    continue
                state_by_asset[name] = {**state, "features": features}
                bar_alerts.extend(evaluate_asset_alerts(name, features, trade_date, index, last_fired))

            breadth = market_breadth(prices)
            market = regime.aggregate_market(state_by_asset, core_assets, breadth_20=breadth)
            current_label = str(market["label"])
            # 状态切换以最近一个非 mixed 状态为基准：mixed 只是「无一致状态」的过渡日
            if current_label != "mixed":
                shift = evaluate_state_shift(previous_label, current_label, trade_date, index, last_fired)
                if shift is not None:
                    bar_alerts.append(shift)
                previous_label = current_label

            alerts_created += self._store.save_bar(
                {
                    "trade_date": trade_date,
                    "label": market["label"],
                    "trend": market["trend"],
                    "vol_bucket": market["vol_bucket"],
                    "confidence": market["confidence"],
                    "breadth_20": market["breadth_20"],
                    "details": {
                        "label_text": market["label_text"],
                        "votes": market["votes"],
                        "consensus": market["consensus"],
                        "required": market["required"],
                        "core_count": market["core_count"],
                        "core_assets": core_assets,
                        "assets": state_by_asset,
                    },
                    "computed_at": utc_now(),
                    "task_id": task_id,
                },
                bar_alerts,
                task_id=task_id,
            )
            for alert in bar_alerts:
                rule_counter[str(alert["rule"])] += 1
                level_counter[str(alert["level"])] += 1
            alert_counter[trade_date] += len(bar_alerts)
            timings.append((time.perf_counter() - bar_started) * 1000.0)

        latest = self._store.latest_state() or {}
        logger.info(
            "回放任务 #%s 状态序列：%d 根 bar，最新 %s=%s",
            task_id,
            len(dates),
            latest.get("trade_date"),
            latest.get("label"),
        )
        return {
            "task_id": task_id,
            "assets": list(loaded),
            "core_assets": [name for name in core_assets if name in loaded],
            "bars_requested": bars,
            "bars_processed": len(dates),
            "start_date": dates[0],
            "end_date": dates[-1],
            "states_written": len(dates),
            "alerts_created": alerts_created,
            "alert_rules": dict(rule_counter),
            "alert_levels": dict(level_counter),
            "alert_days": len([count for count in alert_counter.values() if count]),
            "latest_state": {
                "trade_date": latest.get("trade_date"),
                "label": latest.get("label"),
                "confidence": latest.get("confidence"),
                "breadth_20": latest.get("breadth_20"),
            },
            "per_bar_ms": _timing_summary(timings),
            "started_at": task.get("started_at"),
        }
