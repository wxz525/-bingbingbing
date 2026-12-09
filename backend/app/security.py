"""认证与授权：PBKDF2 口令校验、JWT 签发/校验、角色依赖。

用户来源于环境变量 AUTH_USERS（用户名:密码:角色，逗号分隔），启动时一次性
推导为 PBKDF2 哈希保存在内存中，仓库与镜像内均不落库明文口令。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.errors import ApiError

PBKDF2_ITERATIONS = 120_000
PBKDF2_ALGORITHM = "pbkdf2_sha256"

# 角色等级：高等级自动包含低等级的数据读取权限。
ROLE_LEVELS: dict[str, int] = {"viewer": 1, "analyst": 2, "admin": 3}

bearer_scheme = HTTPBearer(
    auto_error=False,
    description="登录 /api/v1/auth/token 获取的访问令牌，填写时无需 Bearer 前缀",
)


@dataclass(frozen=True)
class AuthUser:
    username: str
    roles: tuple[str, ...]
    password_hash: str = ""

    @property
    def max_level(self) -> int:
        return max((ROLE_LEVELS.get(role, 0) for role in self.roles), default=0)


def hash_password(password: str, *, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), PBKDF2_ITERATIONS)
    encoded = base64.b64encode(digest).decode("ascii")
    return f"{PBKDF2_ALGORITHM}${PBKDF2_ITERATIONS}${salt}${encoded}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, iterations, salt, expected = stored.split("$", 3)
    except ValueError:
        return False
    if algorithm != PBKDF2_ALGORITHM:
        return False
    try:
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), int(iterations))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(base64.b64encode(digest).decode("ascii"), expected)


def parse_users(raw: str) -> dict[str, AuthUser]:
    """解析 AUTH_USERS。非法角色或空用户名会直接抛 ValueError，避免带病启动。"""
    users: dict[str, AuthUser] = {}
    for chunk in (raw or "").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        parts = chunk.split(":")
        if len(parts) < 2 or not parts[0].strip() or not parts[1]:
            raise ValueError(f"AUTH_USERS 配置项格式错误：{chunk!r}，应为 用户名:密码:角色")
        username = parts[0].strip()
        password = parts[1]
        raw_roles = parts[2].split("|") if len(parts) > 2 else ["viewer"]
        roles = tuple(role.strip() for role in raw_roles if role.strip())
        if not roles:
            roles = ("viewer",)
        unknown = [role for role in roles if role not in ROLE_LEVELS]
        if unknown:
            raise ValueError(f"未知角色 {unknown}，支持：{sorted(ROLE_LEVELS)}")
        users[username] = AuthUser(username=username, roles=roles, password_hash=hash_password(password))
    if not users:
        raise ValueError("AUTH_USERS 为空，至少需要配置一个用户")
    return users


def authenticate(users: dict[str, AuthUser], username: str, password: str) -> AuthUser | None:
    user = users.get(username)
    if user is None:
        # 用户不存在时也执行一次哈希，避免通过响应时间枚举用户名。
        verify_password(password, hash_password("timing-equalizer"))
        return None
    if not verify_password(password, user.password_hash):
        return None
    return user


def create_access_token(
    user: AuthUser,
    *,
    secret: str,
    algorithm: str,
    issuer: str,
    expire_minutes: int,
) -> tuple[str, int]:
    now = datetime.now(timezone.utc)
    expires_in = expire_minutes * 60
    payload = {
        "sub": user.username,
        "roles": list(user.roles),
        "iss": issuer,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=expire_minutes)).timestamp()),
    }
    token = jwt.encode(payload, secret, algorithm=algorithm)
    return token, expires_in


def decode_token(token: str, *, secret: str, algorithm: str, issuer: str) -> dict:
    try:
        payload = jwt.decode(token, secret, algorithms=[algorithm], issuer=issuer)
    except jwt.ExpiredSignatureError as exc:
        raise ApiError(401, "TOKEN_EXPIRED", "访问令牌已过期，请重新获取") from exc
    except jwt.InvalidTokenError as exc:
        raise ApiError(401, "INVALID_TOKEN", "访问令牌无效") from exc
    if not payload.get("sub"):
        raise ApiError(401, "INVALID_TOKEN", "访问令牌缺少用户标识")
    return payload


def _settings(request: Request):
    return request.app.state.settings


def auth_enabled(request: Request) -> bool:
    return bool(getattr(_settings(request), "auth_enabled", False))


def _decode_from_request(request: Request, token: str) -> dict:
    settings = _settings(request)
    return decode_token(
        token,
        secret=getattr(settings, "jwt_secret", ""),
        algorithm=getattr(settings, "jwt_algorithm", "HS256"),
        issuer=getattr(settings, "jwt_issuer", "fund-archive-api"),
    )


def get_optional_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> AuthUser | None:
    """认证开启时解析 Bearer Token；未携带返回 None（由 require_roles 决定是否拒绝）。"""
    if credentials is None or not auth_enabled(request):
        return None
    payload = _decode_from_request(request, credentials.credentials)
    users: dict[str, AuthUser] = getattr(request.app.state, "auth_users", {})
    user = users.get(str(payload["sub"]))
    if user is None:
        raise ApiError(401, "INVALID_TOKEN", "令牌对应的用户不存在或已被移除")
    return user


def get_current_user(
    request: Request,
    user: AuthUser | None = Depends(get_optional_user),
) -> AuthUser:
    if not auth_enabled(request):
        return AuthUser(username="anonymous", roles=("admin",))
    if user is None:
        raise ApiError(401, "AUTH_REQUIRED", "该接口需要访问令牌，请先登录")
    return user


def require_roles(*required: str):
    """要求用户至少具备其中一个角色；认证关闭时直接放行（返回 None）。"""
    if not required:
        raise ValueError("require_roles 至少需要一个角色")
    threshold = min(ROLE_LEVELS[role] for role in required)

    def dependency(
        request: Request,
        user: AuthUser | None = Depends(get_optional_user),
    ) -> AuthUser | None:
        if not auth_enabled(request):
            return None
        if user is None:
            raise ApiError(401, "AUTH_REQUIRED", "该数据需要访问令牌，请先登录")
        if user.max_level < threshold:
            raise ApiError(
                403,
                "FORBIDDEN",
                f"当前账号角色不足以访问该数据，需要 {'/'.join(required)} 及以上权限",
            )
        return user

    return dependency
