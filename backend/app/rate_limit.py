"""API 限流：按用户（JWT sub）或客户端 IP 的令牌桶实现。

单进程内存实现，适用于当前 uvicorn 单 worker 部署；多副本部署需替换为
Redis 等共享计数器（README「限流策略」有说明）。
"""
from __future__ import annotations

import time
from collections import OrderedDict

import jwt
from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from app.errors import error_content

SKIP_PREFIXES = ("/health", "/docs", "/redoc", "/openapi.json", "/api/v1/ws/")
MAX_BUCKETS = 5000


class _Bucket:
    __slots__ = ("tokens", "updated_at")

    def __init__(self, tokens: float, updated_at: float) -> None:
        self.tokens = tokens
        self.updated_at = updated_at


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, *, enabled: bool, per_minute: int, burst: int) -> None:
        super().__init__(app)
        self.enabled = enabled
        self.per_minute = max(1, per_minute)
        self.capacity = max(1, burst)
        self.refill_per_second = self.per_minute / 60.0
        self._buckets: OrderedDict[str, _Bucket] = OrderedDict()

    def _identity(self, request: Request) -> str:
        authorization = request.headers.get("authorization", "")
        if authorization.lower().startswith("bearer "):
            token = authorization[7:].strip()
            try:
                payload = jwt.decode(token, options={"verify_signature": False, "verify_exp": False})
                subject = payload.get("sub")
                if subject:
                    return f"user:{subject}"
            except jwt.InvalidTokenError:
                pass
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return f"ip:{forwarded.split(',')[0].strip()}"
        client = request.client
        return f"ip:{client.host if client else 'unknown'}"

    def _consume(self, identity: str, now: float) -> tuple[bool, int, float]:
        bucket = self._buckets.get(identity)
        if bucket is None:
            bucket = _Bucket(tokens=float(self.capacity), updated_at=now)
            self._buckets[identity] = bucket
            if len(self._buckets) > MAX_BUCKETS:
                self._buckets.popitem(last=False)
        else:
            elapsed = max(0.0, now - bucket.updated_at)
            bucket.tokens = min(float(self.capacity), bucket.tokens + elapsed * self.refill_per_second)
            bucket.updated_at = now
            self._buckets.move_to_end(identity)

        if bucket.tokens >= 1.0:
            bucket.tokens -= 1.0
            remaining = int(bucket.tokens)
            allowed = True
        else:
            remaining = 0
            allowed = False
        reset_seconds = max(0.0, (self.capacity - bucket.tokens) / self.refill_per_second)
        return allowed, remaining, reset_seconds

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        path = request.url.path
        if not self.enabled or not path.startswith("/api/") or path.startswith(SKIP_PREFIXES):
            return await call_next(request)

        allowed, remaining, reset_seconds = self._consume(self._identity(request), time.monotonic())
        headers = {
            "X-RateLimit-Limit": str(self.per_minute),
            "X-RateLimit-Burst": str(self.capacity),
            "X-RateLimit-Remaining": str(remaining),
            "X-RateLimit-Reset": str(int(reset_seconds) + 1),
        }
        if not allowed:
            headers["Retry-After"] = str(int(reset_seconds) + 1)
            return JSONResponse(
                status_code=429,
                content=error_content("RATE_LIMITED", "请求过于频繁，请按 Retry-After 提示稍后重试"),
                headers=headers,
            )

        response = await call_next(request)
        for key, value in headers.items():
            response.headers.setdefault(key, value)
        return response
