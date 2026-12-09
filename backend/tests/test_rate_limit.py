"""限流中间件测试：令牌桶行为、响应头、身份隔离与关闭开关。"""
from __future__ import annotations

import jwt
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.rate_limit import RateLimitMiddleware


def _client(*, per_minute: int = 60, burst: int = 3, enabled: bool = True) -> TestClient:
    app = FastAPI()

    @app.get("/api/v1/ping")
    def ping() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/health")
    def health() -> dict[str, bool]:
        return {"ok": True}

    app.add_middleware(RateLimitMiddleware, enabled=enabled, per_minute=per_minute, burst=burst)
    return TestClient(app)


def _identity(subject: str) -> dict[str, str]:
    token = jwt.encode({"sub": subject}, "any-secret", algorithm="HS256")
    return {"Authorization": f"Bearer {token}"}


def test_burst_exhausted_returns_429():
    client = _client(per_minute=60, burst=3)
    for _ in range(3):
        assert client.get("/api/v1/ping").status_code == 200
    response = client.get("/api/v1/ping")
    assert response.status_code == 429
    payload = response.json()
    assert payload["code"] == "RATE_LIMITED"
    assert "Retry-After" in response.headers


def test_rate_limit_headers_present():
    client = _client(per_minute=60, burst=3)
    response = client.get("/api/v1/ping")
    assert response.headers["X-RateLimit-Limit"] == "60"
    assert response.headers["X-RateLimit-Remaining"] == "2"
    assert response.headers["X-RateLimit-Burst"] == "3"
    assert int(response.headers["X-RateLimit-Reset"]) >= 1


def test_health_endpoint_not_limited():
    client = _client(per_minute=60, burst=1)
    for _ in range(10):
        assert client.get("/health").status_code == 200


def test_disabled_middleware_never_limits():
    client = _client(per_minute=60, burst=1, enabled=False)
    for _ in range(10):
        assert client.get("/api/v1/ping").status_code == 200


def test_identities_have_independent_buckets():
    client = _client(per_minute=60, burst=2)
    for _ in range(2):
        assert client.get("/api/v1/ping", headers=_identity("alice")).status_code == 200
    assert client.get("/api/v1/ping", headers=_identity("alice")).status_code == 429
    assert client.get("/api/v1/ping", headers=_identity("bob")).status_code == 200
