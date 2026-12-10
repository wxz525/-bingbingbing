"""实时行情 WebSocket：订阅、心跳、异动预警与服务端主动推送。

协议（版本 1）：
  客户端 -> 服务端
    {"action": "ping"}
    {"action": "subscribe", "assets": ["沪深300", ...], "interval": 5}
    {"action": "unsubscribe"}
    {"action": "status"}
  服务端 -> 客户端
    {"type": "hello", "protocol_version": 1, ...}
    {"type": "pong", "ts": "..."}
    {"type": "subscribed", "assets": [...], "unknown": [...], "interval": 5}
    {"type": "snapshot", "items": [...], "alerts": [...], "missing": [...]}
    {"type": "pipeline", "state": {...}, "alerts": [...]}   # 市场状态/预警（有快照时）
    {"type": "heartbeat", "ts": "..."}
    {"type": "status", ...}
    {"type": "error", "code": "...", "message": "..."}
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.errors import ApiError
from app.security import decode_token

logger = logging.getLogger(__name__)

router = APIRouter(tags=["realtime"])

WS_PROTOCOL_VERSION = 1
ALERT_DEDUPE_SECONDS = 300.0


def _iso_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class QuoteCache:
    """按 TTL 缓存全部资产的最新报价与日变动，避免 WS 每次推送都全量查库。"""

    def __init__(self, service: Any, ttl_seconds: float = 30.0) -> None:
        self._service = service
        self._ttl = ttl_seconds
        self._lock = threading.Lock()
        self._quotes: dict[str, dict[str, Any]] = {}
        self._names: list[str] = []
        self._loaded_at = 0.0

    def _refresh(self, force: bool = False) -> None:
        with self._lock:
            if not force and self._quotes and time.monotonic() - self._loaded_at < self._ttl:
                return
            quotes: dict[str, dict[str, Any]] = {}
            try:
                assets = self._service.list_assets().items
            except Exception:
                logger.exception("加载行情资产列表失败")
                assets = []
            for asset in assets:
                try:
                    series = self._service.get_series(asset.name)
                except ApiError:
                    continue
                except Exception:
                    logger.warning("读取行情序列失败：%s", asset.name, exc_info=True)
                    continue
                points = series.points or []
                if not points:
                    continue
                latest_date = str(points[-1][0])
                latest_value = float(points[-1][1])
                previous_value = float(points[-2][1]) if len(points) > 1 else latest_value
                change = latest_value - previous_value
                change_pct = (change / previous_value * 100.0) if previous_value else 0.0
                quotes[asset.name] = {
                    "name": asset.name,
                    "category": asset.category,
                    "date": latest_date,
                    "value": round(latest_value, 6),
                    "change": round(change, 6),
                    "change_pct": round(change_pct, 4),
                }
            self._quotes = quotes
            self._names = list(quotes)
            self._loaded_at = time.monotonic()

    def all_names(self) -> list[str]:
        self._refresh()
        return list(self._names)

    def warm(self) -> None:
        """启动时预热行情缓存，避免首个 WebSocket 订阅承担全量加载耗时。"""
        try:
            self._refresh(force=True)
            logger.info("行情缓存预热完成：%d 个资产", len(self._names))
        except Exception:
            logger.warning("行情缓存预热失败", exc_info=True)

    def snapshot(self, names: list[str]) -> tuple[list[dict[str, Any]], list[str]]:
        self._refresh()
        found: list[dict[str, Any]] = []
        missing: list[str] = []
        for name in names:
            quote = self._quotes.get(name)
            if quote is None:
                missing.append(name)
            else:
                found.append(quote)
        return found, missing


async def _send_error(websocket: WebSocket, code: str, message: str) -> None:
    await websocket.send_json({"type": "error", "code": code, "message": message, "ts": _iso_now()})


def _pipeline_frame(store: Any) -> dict[str, Any] | None:
    """最新市场状态 + 最近预警；没有任何状态快照时返回 None（不发送空帧）。"""
    state = store.latest_state()
    if state is None:
        return None
    return {
        "type": "pipeline",
        "ts": _iso_now(),
        "state": state,
        "alerts": store.list_alerts(limit=5),
    }


async def _push_pipeline(websocket: WebSocket, store: Any) -> None:
    try:
        frame = await asyncio.to_thread(_pipeline_frame, store)
    except Exception:
        logger.warning("读取市场状态快照失败，跳过 pipeline 帧", exc_info=True)
        return
    if frame is not None:
        await websocket.send_json(frame)


async def _push_snapshot(
    websocket: WebSocket,
    cache: QuoteCache,
    subscribed: list[str],
    threshold: float,
    alert_state: dict[str, float],
) -> None:
    if not subscribed:
        await websocket.send_json({"type": "heartbeat", "ts": _iso_now()})
        return
    items, missing = await asyncio.to_thread(cache.snapshot, list(subscribed))
    now = time.monotonic()
    alerts: list[dict[str, Any]] = []
    for item in items:
        change_pct = float(item["change_pct"])
        if abs(change_pct) < threshold:
            continue
        last_sent = alert_state.get(item["name"], 0.0)
        if now - last_sent < ALERT_DEDUPE_SECONDS:
            continue
        alert_state[item["name"]] = now
        direction = "上涨" if change_pct > 0 else "下跌"
        alerts.append(
            {
                "name": item["name"],
                "level": "warning",
                "change_pct": change_pct,
                "threshold": threshold,
                "message": f"{item['name']} 较上一交易日{direction} {abs(change_pct):.2f}%，超过 {threshold:.2f}% 阈值",
            }
        )
    await websocket.send_json(
        {
            "type": "snapshot",
            "ts": _iso_now(),
            "items": items,
            "alerts": alerts,
            "missing": missing,
        }
    )
    store = getattr(websocket.app.state, "pipeline_store", None)
    if store is not None:
        await _push_pipeline(websocket, store)


@router.websocket("/api/v1/ws/market")
async def market_stream(websocket: WebSocket) -> None:
    settings = websocket.app.state.settings
    username: str | None = None
    if bool(getattr(settings, "auth_enabled", False)):
        token = websocket.query_params.get("token", "").strip()
        if not token:
            await websocket.close(code=4401, reason="AUTH_REQUIRED")
            return
        try:
            payload = decode_token(
                token,
                secret=getattr(settings, "jwt_secret", ""),
                algorithm=getattr(settings, "jwt_algorithm", "HS256"),
                issuer=getattr(settings, "jwt_issuer", "fund-archive-api"),
            )
        except ApiError:
            await websocket.close(code=4401, reason="INVALID_TOKEN")
            return
        username = str(payload["sub"])

    cache: QuoteCache = websocket.app.state.quote_cache
    interval = float(getattr(settings, "ws_interval_seconds", 5))
    max_assets = int(getattr(settings, "ws_max_assets", 10))
    threshold = float(getattr(settings, "ws_alert_threshold", 3.0))

    await websocket.accept()
    websocket.app.state.ws_clients = int(getattr(websocket.app.state, "ws_clients", 0)) + 1
    subscribed: list[str] = []
    alert_state: dict[str, float] = {}

    try:
        await websocket.send_json(
            {
                "type": "hello",
                "protocol_version": WS_PROTOCOL_VERSION,
                "auth": username or "anonymous",
                "interval": interval,
                "max_assets": max_assets,
                "alert_threshold": threshold,
                "server_time": _iso_now(),
            }
        )
        next_push = time.monotonic() + interval
        while True:
            timeout = max(0.05, next_push - time.monotonic())
            message: dict[str, Any] | None = None
            try:
                message = await asyncio.wait_for(websocket.receive_json(), timeout=timeout)
            except asyncio.TimeoutError:
                message = None
            except WebSocketDisconnect:
                break
            except Exception:
                await _send_error(websocket, "INVALID_MESSAGE", "消息必须是合法的 JSON 对象")
                message = None

            if message is not None:
                action = message.get("action")
                if action == "ping":
                    await websocket.send_json({"type": "pong", "ts": _iso_now()})
                elif action == "status":
                    known = await asyncio.to_thread(cache.all_names)
                    await websocket.send_json(
                        {
                            "type": "status",
                            "ts": _iso_now(),
                            "asset_count": len(known),
                            "subscribed": subscribed,
                            "interval": interval,
                        }
                    )
                elif action == "subscribe":
                    raw_assets = message.get("assets")
                    if not isinstance(raw_assets, list) or not all(isinstance(item, str) for item in raw_assets):
                        await _send_error(websocket, "INVALID_MESSAGE", "assets 必须为字符串数组")
                    else:
                        requested = [item.strip() for item in raw_assets if item.strip()][:max_assets]
                        raw_interval = message.get("interval")
                        if isinstance(raw_interval, (int, float)):
                            interval = max(1.0, min(60.0, float(raw_interval)))
                        known = set(await asyncio.to_thread(cache.all_names))
                        subscribed = [name for name in requested if name in known]
                        unknown = [name for name in requested if name not in known]
                        await websocket.send_json(
                            {
                                "type": "subscribed",
                                "ts": _iso_now(),
                                "assets": subscribed,
                                "unknown": unknown,
                                "interval": interval,
                            }
                        )
                        if subscribed:
                            await _push_snapshot(websocket, cache, subscribed, threshold, alert_state)
                        next_push = time.monotonic() + interval
                elif action == "unsubscribe":
                    subscribed = []
                    await websocket.send_json({"type": "unsubscribed", "ts": _iso_now()})
                else:
                    await _send_error(websocket, "UNKNOWN_ACTION", f"不支持的操作：{action!r}")

            if time.monotonic() >= next_push:
                await _push_snapshot(websocket, cache, subscribed, threshold, alert_state)
                next_push = time.monotonic() + interval
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("WebSocket 连接异常")
        try:
            await websocket.close(code=1011)
        except Exception:
            pass
    finally:
        websocket.app.state.ws_clients = max(0, int(getattr(websocket.app.state, "ws_clients", 1)) - 1)
