"""认证 / 权限测试：JWT 签发、口令校验、角色门禁与异常场景。"""
from __future__ import annotations

import time
from types import SimpleNamespace

import jwt
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.api import twitter_router
from app.auth import auth_router
from app.errors import register_exception_handlers
from app.schemas import TwitterPostsResponse
from app.security import parse_users, require_roles

SECRET = "unit-test-secret-key-0123456789"


class StubTwitterService:
    def query_posts(self, start, end, keyword, tweet_type, limit, offset):
        return TwitterPostsResponse(items=[], total=0, limit=limit, offset=offset)


def _settings(**overrides):
    base = dict(
        auth_enabled=True,
        auth_users="admin:Admin123:admin,analyst:Analyst123:analyst,viewer:Viewer123:viewer",
        jwt_secret=SECRET,
        jwt_algorithm="HS256",
        jwt_issuer="fund-archive-api",
        access_token_expire_minutes=30,
        cors_origins=["http://localhost:5173"],
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _client(settings) -> TestClient:
    app = FastAPI()
    app.state.settings = settings
    app.state.auth_users = parse_users(settings.auth_users)
    app.state.twitter_service = StubTwitterService()
    app.include_router(auth_router)
    app.include_router(twitter_router, dependencies=[Depends(require_roles("analyst"))])
    register_exception_handlers(app)
    return TestClient(app)


def _token(client: TestClient, username: str, password: str) -> str:
    response = client.post("/api/v1/auth/token", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_token_success_shape():
    client = _client(_settings())
    response = client.post("/api/v1/auth/token", json={"username": "analyst", "password": "Analyst123"})
    payload = response.json()
    assert response.status_code == 200
    assert payload["token_type"] == "bearer"
    assert payload["expires_in"] == 1800
    assert payload["roles"] == ["analyst"]
    claims = jwt.decode(payload["access_token"], SECRET, algorithms=["HS256"], issuer="fund-archive-api")
    assert claims["sub"] == "analyst"


def test_token_wrong_password_401():
    client = _client(_settings())
    response = client.post("/api/v1/auth/token", json={"username": "analyst", "password": "wrong"})
    assert response.status_code == 401
    assert response.json()["code"] == "INVALID_CREDENTIALS"


def test_token_unknown_user_401():
    client = _client(_settings())
    response = client.post("/api/v1/auth/token", json={"username": "nobody", "password": "whatever"})
    assert response.status_code == 401
    assert response.json()["code"] == "INVALID_CREDENTIALS"


def test_token_validation_400():
    client = _client(_settings())
    response = client.post("/api/v1/auth/token", json={"username": "", "password": ""})
    assert response.status_code == 400
    payload = response.json()
    assert payload["code"] == "VALIDATION_ERROR"
    assert "username" in payload["field_errors"]


def test_token_when_auth_disabled_400():
    client = _client(_settings(auth_enabled=False))
    response = client.post("/api/v1/auth/token", json={"username": "admin", "password": "Admin123"})
    assert response.status_code == 400
    assert response.json()["code"] == "AUTH_DISABLED"


def test_me_requires_token():
    client = _client(_settings())
    response = client.get("/api/v1/auth/me")
    assert response.status_code == 401
    assert response.json()["code"] == "AUTH_REQUIRED"


def test_me_returns_identity():
    client = _client(_settings())
    token = _token(client, "admin", "Admin123")
    response = client.get("/api/v1/auth/me", headers=_headers(token))
    assert response.status_code == 200
    payload = response.json()
    assert payload == {"username": "admin", "roles": ["admin"], "auth_enabled": True}


def test_me_invalid_token_401():
    client = _client(_settings())
    response = client.get("/api/v1/auth/me", headers=_headers("not-a-jwt"))
    assert response.status_code == 401
    assert response.json()["code"] == "INVALID_TOKEN"


def test_me_expired_token_401():
    client = _client(_settings())
    expired = jwt.encode(
        {"sub": "admin", "roles": ["admin"], "iss": "fund-archive-api", "exp": int(time.time()) - 10},
        SECRET,
        algorithm="HS256",
    )
    response = client.get("/api/v1/auth/me", headers=_headers(expired))
    assert response.status_code == 401
    assert response.json()["code"] == "TOKEN_EXPIRED"


def test_me_token_for_removed_user_401():
    client = _client(_settings())
    orphan = jwt.encode(
        {"sub": "ghost", "roles": ["viewer"], "iss": "fund-archive-api", "exp": int(time.time()) + 600},
        SECRET,
        algorithm="HS256",
    )
    response = client.get("/api/v1/auth/me", headers=_headers(orphan))
    assert response.status_code == 401
    assert response.json()["code"] == "INVALID_TOKEN"


def test_anonymous_cannot_read_restricted_data():
    client = _client(_settings())
    response = client.get("/api/v1/twitter/posts")
    assert response.status_code == 401
    assert response.json()["code"] == "AUTH_REQUIRED"


def test_viewer_forbidden_on_restricted_data():
    client = _client(_settings())
    token = _token(client, "viewer", "Viewer123")
    response = client.get("/api/v1/twitter/posts", headers=_headers(token))
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


@pytest.mark.parametrize("username,password", [("analyst", "Analyst123"), ("admin", "Admin123")])
def test_analyst_and_admin_can_read_restricted_data(username, password):
    client = _client(_settings())
    token = _token(client, username, password)
    response = client.get("/api/v1/twitter/posts", headers=_headers(token))
    assert response.status_code == 200
    assert response.json()["total"] == 0


def test_auth_disabled_allows_restricted_data():
    client = _client(_settings(auth_enabled=False))
    response = client.get("/api/v1/twitter/posts")
    assert response.status_code == 200
    me = client.get("/api/v1/auth/me")
    assert me.json() == {"username": "anonymous", "roles": ["admin"], "auth_enabled": False}


def test_parse_users_rejects_unknown_role():
    with pytest.raises(ValueError):
        parse_users("admin:secret:root")


def test_parse_users_rejects_empty_config():
    with pytest.raises(ValueError):
        parse_users("")
