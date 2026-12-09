"""系统接口：存活探针与管理员数据状态。"""
from __future__ import annotations

import time
from pathlib import Path

from fastapi import APIRouter, Depends, Request

from app import __version__
from app.errors import ERROR_RESPONSES
from app.schemas import DatasetStatus, HealthResponse, RateLimitStatus, SystemStatusResponse
from app.security import require_roles

health_router = APIRouter(tags=["system"])

admin_router = APIRouter(
    prefix="/api/v1/admin",
    tags=["admin"],
    responses=ERROR_RESPONSES,
    dependencies=[Depends(require_roles("admin"))],
)

DATASET_ENTRIES: tuple[tuple[str, str], ...] = (
    ("market", "market_db_path"),
    ("indicator", "indicator_db_path"),
    ("calendar", "calendar_db_path"),
    ("twitter", "twitter_db_path"),
    ("wechat", "wechat_db_path"),
    ("futures", "futures_db_path"),
)


@health_router.get(
    "/health",
    response_model=HealthResponse,
    summary="存活探针",
    description="不校验令牌、不计入限流，用于容器 healthcheck 与负载均衡探活。",
)
def health(request: Request) -> HealthResponse:
    started_at = float(getattr(request.app.state, "started_at", time.monotonic()))
    return HealthResponse(
        status="ok",
        version=__version__,
        uptime_seconds=round(time.monotonic() - started_at, 3),
    )


@admin_router.get(
    "/status",
    response_model=SystemStatusResponse,
    summary="数据与运行状态（仅 admin）",
    description="返回各 SQLite 数据源文件是否存在及体积、认证与限流开关、当前 WebSocket 连接数。",
)
def system_status(request: Request) -> SystemStatusResponse:
    settings = request.app.state.settings
    datasets: list[DatasetStatus] = []
    for name, attribute in DATASET_ENTRIES:
        raw_path = getattr(settings, attribute, None)
        if raw_path is None:
            continue
        path = Path(raw_path)
        datasets.append(
            DatasetStatus(
                name=name,
                path=str(path),
                exists=path.exists(),
                size_bytes=path.stat().st_size if path.exists() else 0,
            )
        )
    return SystemStatusResponse(
        version=__version__,
        auth_enabled=bool(getattr(settings, "auth_enabled", False)),
        rate_limit=RateLimitStatus(
            enabled=bool(getattr(settings, "rate_limit_enabled", False)),
            per_minute=int(getattr(settings, "rate_limit_per_minute", 0)),
            burst=int(getattr(settings, "rate_limit_burst", 0)),
        ),
        datasets=datasets,
        websocket_clients=int(getattr(request.app.state, "ws_clients", 0)),
    )
