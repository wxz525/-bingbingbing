"""市场状态与风险预警 API。

- ``POST /api/v1/pipeline/tasks``：提交回放任务（异步，立即返回任务号）
- ``GET  /api/v1/pipeline/tasks`` / ``/tasks/{id}``：任务状态与耗时
- ``GET  /api/v1/pipeline/state/latest`` / ``/states``：已落库的市场状态
- ``GET  /api/v1/pipeline/alerts``：已落库的预警事件
- ``POST /api/v1/pipeline/demo/seed`` / ``DELETE /api/v1/pipeline/demo``：演示数据生成/清理
"""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Query, Request

from app.errors import (
    ERROR_RESPONSES,
    ApiError,
    PipelineInvalidDateRange,
    PipelineRangeTooLarge,
    PipelineStateNotFound,
    PipelineTaskNotFound,
    PipelineUnknownAsset,
)
from app.pipeline.demo import purge_demo_data, seed_demo_data
from app.pipeline.source import PipelineDataError, known_assets
from app.pipeline.store import PipelineStore
from app.schemas import (
    PipelineAlertListResponse,
    PipelineAlertRange,
    PipelineAlertSummary,
    PipelineDemoPurgeResponse,
    PipelineDemoSeedResponse,
    PipelineStateItem,
    PipelineStateListResponse,
    PipelineTaskInfo,
    PipelineTaskListResponse,
    PipelineTaskRequest,
)

logger = logging.getLogger(__name__)

# 单次查询的最大日历跨度（约 5 年）；防止前端误传超大区间导致全表扫描。
MAX_ALERT_RANGE_DAYS = 1830

pipeline_router = APIRouter(prefix="/api/v1/pipeline", tags=["pipeline"], responses=ERROR_RESPONSES)


def _store(request: Request) -> PipelineStore:
    store = getattr(request.app.state, "pipeline_store", None)
    if store is None:
        raise ApiError(503, "PIPELINE_DISABLED", "流水线未启用，请检查 PIPELINE_ENABLED 配置")
    return store


def _settings(request: Request) -> Any:
    return request.app.state.settings


def _core_assets(request: Request) -> list[str]:
    settings = _settings(request)
    return list(getattr(settings, "pipeline_core_asset_list", []) or [])


def _market_db(request: Request) -> Path:
    return Path(_settings(request).market_db_path)


def _validate_date(value: str | None, field: str) -> str | None:
    """正则已保证 YYYY-MM-DD 外形，这里再拦住 2026-02-31 这类日历非法值。"""
    if not value:
        return None
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError as exc:
        raise PipelineInvalidDateRange({field: f"{value} 不是有效日期（YYYY-MM-DD）"}) from exc
    return value


def _validate_assets(request: Request, assets: list[str]) -> None:
    """提交前校验资产是否存在于行情库；库不可读时跳过，由任务记录失败原因。"""
    try:
        known = set(known_assets(_market_db(request)))
    except PipelineDataError as exc:
        logger.warning("提交任务时无法读取行情库，跳过资产校验：%s", exc)
        return
    unknown = [name for name in assets if name not in known]
    if unknown:
        raise PipelineUnknownAsset(unknown)


@pipeline_router.post("/tasks", response_model=PipelineTaskInfo, status_code=202)
def submit_task(request: Request, payload: PipelineTaskRequest) -> PipelineTaskInfo:
    store = _store(request)
    assets = payload.assets or _core_assets(request)
    core_assets = payload.core_assets or _core_assets(request)
    if not assets:
        raise ApiError(400, "PIPELINE_NO_ASSETS", "没有可回放的资产，请在请求中指定 assets")
    _validate_assets(request, assets)
    task = store.enqueue_task(
        payload.task_type,
        {
            "assets": assets,
            "core_assets": core_assets,
            "bars": payload.bars,
        },
        max_attempts=int(getattr(_settings(request), "pipeline_max_attempts", 3)),
    )
    logger.info("API 提交任务 #%s：assets=%d bars=%s", task["id"], len(assets), payload.bars)
    return PipelineTaskInfo.model_validate(task)


@pipeline_router.get("/tasks", response_model=PipelineTaskListResponse)
def list_tasks(request: Request, limit: int = Query(default=20, ge=1, le=100)) -> PipelineTaskListResponse:
    items = _store(request).list_tasks(limit=limit)
    return PipelineTaskListResponse(items=[PipelineTaskInfo.model_validate(item) for item in items])


@pipeline_router.get("/tasks/{task_id}", response_model=PipelineTaskInfo)
def get_task(request: Request, task_id: int) -> PipelineTaskInfo:
    task = _store(request).get_task(task_id)
    if task is None:
        raise PipelineTaskNotFound(task_id)
    return PipelineTaskInfo.model_validate(task)


@pipeline_router.get("/state/latest", response_model=PipelineStateItem)
def latest_state(request: Request) -> PipelineStateItem:
    state = _store(request).latest_state()
    if state is None:
        raise PipelineStateNotFound()
    return PipelineStateItem.model_validate(state)


@pipeline_router.get("/states", response_model=PipelineStateListResponse)
def list_states(request: Request, limit: int = Query(default=30, ge=1, le=500)) -> PipelineStateListResponse:
    items = _store(request).state_history(limit=limit)
    return PipelineStateListResponse(items=[PipelineStateItem.model_validate(item) for item in items])


@pipeline_router.get("/alerts", response_model=PipelineAlertListResponse)
def list_alerts(
    request: Request,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=100000),
    level: str | None = Query(default=None, pattern="^(warning|high)$"),
    trade_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    start_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    asset: str | None = Query(default=None, max_length=64, description="按资产名（scope）精确过滤"),
    rule: str | None = Query(
        default=None, pattern="^(PRICE_MOVE|VOL_SPIKE|DRAWDOWN|STATE_SHIFT)$"
    ),
    order: str = Query(default="date", pattern="^(date|risk)$", description="date：日期倒序；risk：风险级别优先"),
) -> PipelineAlertListResponse:
    """预警事件列表 + 服务端聚合 + 库内日期范围。

    ``total`` 始终是全库总数，``filtered_total`` 才是当前筛选结果数，二者不可混用。
    """
    store = _store(request)
    start = _validate_date(start_date, "start_date")
    end = _validate_date(end_date, "end_date")
    _validate_date(trade_date, "trade_date")
    if start and end:
        start_day = datetime.strptime(start, "%Y-%m-%d").date()
        end_day = datetime.strptime(end, "%Y-%m-%d").date()
        if start_day > end_day:
            raise PipelineInvalidDateRange({"start_date": "起始日期不能晚于结束日期"})
        if (end_day - start_day).days > MAX_ALERT_RANGE_DAYS:
            raise PipelineRangeTooLarge(MAX_ALERT_RANGE_DAYS)

    filters: dict[str, Any] = {
        "trade_date": trade_date,
        "start_date": start,
        "end_date": end,
        "level": level,
        "asset": asset,
        "rule": rule,
    }
    items = store.list_alerts(limit=limit, offset=offset, order=order, **filters)
    summary = store.alert_summary(**filters)
    bounds = store.alert_bounds()
    return PipelineAlertListResponse(
        items=items,
        total=store.count_alerts(),
        filtered_total=summary["total"],
        offset=offset,
        range=PipelineAlertRange(
            min_date=bounds["min_date"],
            max_date=bounds["max_date"],
            latest_date=bounds["max_date"],
            assets=summary["asset_names"],
            trading_dates=store.trading_dates(),
        ),
        summary=PipelineAlertSummary(
            high=summary["high"],
            warning=summary["warning"],
            assets=summary["assets"],
            days=summary["days"],
            by_rule=summary["by_rule"],
            top_assets=summary["top_assets"],
            peak_date=summary["peak_date"],
            peak_count=summary["peak_count"],
            previous_total=summary["previous_total"],
        ),
    )


@pipeline_router.post("/demo/seed", response_model=PipelineDemoSeedResponse)
def seed_demo(request: Request, days: int = Query(default=400, ge=200, le=2000)) -> PipelineDemoSeedResponse:
    summary = seed_demo_data(_market_db(request), days=days)
    return PipelineDemoSeedResponse.model_validate(summary)


@pipeline_router.delete("/demo", response_model=PipelineDemoPurgeResponse)
def purge_demo(request: Request) -> PipelineDemoPurgeResponse:
    summary = purge_demo_data(_market_db(request))
    return PipelineDemoPurgeResponse.model_validate(summary)
