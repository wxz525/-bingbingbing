"""认证接口：签发 JWT 与查询当前身份。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.errors import ERROR_RESPONSES, ApiError
from app.schemas import TokenRequest, TokenResponse, UserInfo
from app.security import (
    AuthUser,
    authenticate,
    auth_enabled,
    create_access_token,
    get_current_user,
)

auth_router = APIRouter(prefix="/api/v1/auth", tags=["auth"], responses=ERROR_RESPONSES)


@auth_router.post(
    "/token",
    response_model=TokenResponse,
    summary="登录并获取访问令牌",
    description="校验 AUTH_USERS 中的账号口令，成功后返回 HS256 签名的 JWT，后续请求置于 Authorization: Bearer <token>。",
)
def issue_token(payload: TokenRequest, request: Request) -> TokenResponse:
    settings = request.app.state.settings
    if not auth_enabled(request):
        raise ApiError(400, "AUTH_DISABLED", "当前实例未启用认证（AUTH_ENABLED=false），无需登录")
    users = getattr(request.app.state, "auth_users", {})
    user = authenticate(users, payload.username, payload.password)
    if user is None:
        raise ApiError(401, "INVALID_CREDENTIALS", "用户名或密码错误")
    token, expires_in = create_access_token(
        user,
        secret=getattr(settings, "jwt_secret", ""),
        algorithm=getattr(settings, "jwt_algorithm", "HS256"),
        issuer=getattr(settings, "jwt_issuer", "fund-archive-api"),
        expire_minutes=int(getattr(settings, "access_token_expire_minutes", 120)),
    )
    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in=expires_in,
        roles=list(user.roles),
    )


@auth_router.get(
    "/me",
    response_model=UserInfo,
    summary="查询当前令牌身份",
    description="认证关闭时返回 anonymous（等价 admin），便于前端判断是否需要登录页。",
)
def whoami(request: Request, user: AuthUser = Depends(get_current_user)) -> UserInfo:
    return UserInfo(
        username=user.username,
        roles=list(user.roles),
        auth_enabled=auth_enabled(request),
    )
