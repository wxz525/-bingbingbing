"""WebSocket 实时行情测试：握手、订阅、快照、预警、心跳与鉴权。"""
from __future__ import annotations

import time
from datetime import date
from types import SimpleNamespace

import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.realtime import QuoteCache
from app.realtime import router as realtime_router
from app.schemas import MarketAssetInfo, MarketAssetListResponse, MarketSeriesResponse

SECRET = "ws-unit-test-secret-0123456789"
SERIES = {
    "沪深300": [("2024-01-02", 100.0), ("2024-01-03", 104.0)],
    "COMEX黄金期货": [("2024-01-02", 200.0), ("2024-01-03", 201.0)],
}


class StubMarketService:
    def list_assets(self) -> MarketAssetListResponse:
        items = [
            MarketAssetInfo(
                name=name,
                category="测试",
                field="close",
                start_date=date(2024, 1, 2),
                end_date=date(2024, 1, 3),
                row_count=len(points),
            )
            for name, points in SERIES.items()
        ]
        return MarketAssetListResponse(items=items)

    def get_series(self, name: str) -> MarketSeriesResponse:
        points = SERIES[name]
        return MarketSeriesResponse(
            name=name,
            category="测试",
            field="close",
            start_date=date(2024, 1, 2),
            end_date=date(2024, 1, 3),
            points=points,
        )


def _settings(**overrides) -> SimpleNamespace:
    base = dict(
        auth_enabled=False,
        jwt_secret=SECRET,
        jwt_algorithm="HS256",
        jwt_issuer="fund-archive-api",
        ws_interval_seconds=30,
        ws_max_assets=10,
        ws_alert_threshold=3.0,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _client(settings: SimpleNamespace | None = None) -> TestClient:
    settings = settings or _settings()
    app = FastAPI()
    app.state.settings = settings
    app.state.ws_clients = 0
    app.state.quote_cache = QuoteCache(StubMarketService(), ttl_seconds=0.0)
    app.include_router(realtime_router)
    return TestClient(app)


def _token(subject: str = "analyst") -> str:
    return jwt.encode(
        {
            "sub": subject,
            "roles": ["analyst"],
            "iss": "fund-archive-api",
            "exp": int(time.time()) + 600,
        },
        SECRET,
        algorithm="HS256",
    )


def test_hello_frame():
    with _client().websocket_connect("/api/v1/ws/market") as websocket:
        hello = websocket.receive_json()
        assert hello["type"] == "hello"
        assert hello["protocol_version"] == 1
        assert hello["auth"] == "anonymous"
        assert hello["max_assets"] == 10
        assert hello["alert_threshold"] == 3.0


def test_subscribe_returns_snapshot_and_alert():
    with _client().websocket_connect("/api/v1/ws/market") as websocket:
        websocket.receive_json()
        websocket.send_json({"action": "subscribe", "assets": ["沪深300", "COMEX黄金期货", "不存在"], "interval": 5})
        subscribed = websocket.receive_json()
        assert subscribed["type"] == "subscribed"
        assert subscribed["assets"] == ["沪深300", "COMEX黄金期货"]
        assert subscribed["unknown"] == ["不存在"]
        assert subscribed["interval"] == 5

        snapshot = websocket.receive_json()
        assert snapshot["type"] == "snapshot"
        assert [item["name"] for item in snapshot["items"]] == ["沪深300", "COMEX黄金期货"]
        assert snapshot["items"][0]["value"] == 104.0
        assert snapshot["items"][0]["change_pct"] == 4.0
        assert snapshot["missing"] == []
        assert len(snapshot["alerts"]) == 1
        assert snapshot["alerts"][0]["name"] == "沪深300"
        assert "4.00%" in snapshot["alerts"][0]["message"]


def test_ping_pong():
    with _client().websocket_connect("/api/v1/ws/market") as websocket:
        websocket.receive_json()
        websocket.send_json({"action": "ping"})
        pong = websocket.receive_json()
        assert pong["type"] == "pong"
        assert "ts" in pong


def test_status_action():
    with _client().websocket_connect("/api/v1/ws/market") as websocket:
        websocket.receive_json()
        websocket.send_json({"action": "status"})
        status = websocket.receive_json()
        assert status["type"] == "status"
        assert status["asset_count"] == 2
        assert status["subscribed"] == []


def test_unsubscribe():
    with _client().websocket_connect("/api/v1/ws/market") as websocket:
        websocket.receive_json()
        websocket.send_json({"action": "subscribe", "assets": ["沪深300"]})
        websocket.receive_json()
        websocket.receive_json()
        websocket.send_json({"action": "unsubscribe"})
        assert websocket.receive_json()["type"] == "unsubscribed"


def test_invalid_json_message():
    with _client().websocket_connect("/api/v1/ws/market") as websocket:
        websocket.receive_json()
        websocket.send_text("{not-json")
        error = websocket.receive_json()
        assert error["type"] == "error"
        assert error["code"] == "INVALID_MESSAGE"


def test_unknown_action():
    with _client().websocket_connect("/api/v1/ws/market") as websocket:
        websocket.receive_json()
        websocket.send_json({"action": "explode"})
        error = websocket.receive_json()
        assert error["code"] == "UNKNOWN_ACTION"


def test_subscribe_requires_string_array():
    with _client().websocket_connect("/api/v1/ws/market") as websocket:
        websocket.receive_json()
        websocket.send_json({"action": "subscribe", "assets": "沪深300"})
        error = websocket.receive_json()
        assert error["code"] == "INVALID_MESSAGE"


def test_missing_token_rejected():
    client = _client(_settings(auth_enabled=True))
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/api/v1/ws/market"):
            pass
    assert exc.value.code == 4401


def test_invalid_token_rejected():
    client = _client(_settings(auth_enabled=True))
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/api/v1/ws/market?token=bad-token"):
            pass
    assert exc.value.code == 4401


def test_valid_token_accepted():
    client = _client(_settings(auth_enabled=True))
    with client.websocket_connect(f"/api/v1/ws/market?token={_token()}") as websocket:
        hello = websocket.receive_json()
        assert hello["auth"] == "analyst"
