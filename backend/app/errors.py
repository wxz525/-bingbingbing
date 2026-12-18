import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.schemas import ErrorResponse

logger = logging.getLogger(__name__)


class ApiError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        field_errors: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.field_errors = field_errors or {}


class MarketAssetNotFound(ApiError):
    def __init__(self) -> None:
        super().__init__(404, "MARKET_ASSET_NOT_FOUND", "行情标的或数据文件不存在")


class NewsNotFound(ApiError):
    def __init__(self) -> None:
        super().__init__(404, "NEWS_NOT_FOUND", "新闻不存在或索引尚未构建完成")


class SummaryNotFound(ApiError):
    def __init__(self) -> None:
        super().__init__(404, "SUMMARY_NOT_FOUND", "资金流摘要不存在")


class FuturesTurnoverNotFound(ApiError):
    def __init__(self) -> None:
        super().__init__(404, "FUTURES_TURNOVER_NOT_FOUND", "商品期货日成交额记录不存在")


class IndicatorNotFound(ApiError):
    def __init__(self) -> None:
        super().__init__(404, "INDICATOR_NOT_FOUND", "宏观指标不存在")


class PipelineTaskNotFound(ApiError):
    def __init__(self, task_id: int) -> None:
        super().__init__(404, "PIPELINE_TASK_NOT_FOUND", f"流水线任务 {task_id} 不存在")


class PipelineStateNotFound(ApiError):
    def __init__(self) -> None:
        super().__init__(404, "PIPELINE_STATE_NOT_FOUND", "尚无市场状态快照，请先提交一次回放任务")


class PipelineUnknownAsset(ApiError):
    def __init__(self, unknown: list[str]) -> None:
        super().__init__(
            400,
            "PIPELINE_UNKNOWN_ASSET",
            "存在行情库中不存在的资产",
            {"assets": "、".join(unknown)},
        )


class PipelineInvalidDateRange(ApiError):
    def __init__(self, field_errors: dict[str, str]) -> None:
        super().__init__(
            400,
            "PIPELINE_INVALID_DATE_RANGE",
            "日期范围不合法，请检查起始日期与结束日期",
            field_errors,
        )


class PipelineRangeTooLarge(ApiError):
    def __init__(self, max_days: int) -> None:
        super().__init__(
            400,
            "PIPELINE_RANGE_TOO_LARGE",
            f"查询区间不能超过 {max_days} 天",
            {"end_date": f"起止日期跨度超过 {max_days} 天"},
        )


class AnnotationEventNotFound(ApiError):
    def __init__(self, event_id: str) -> None:
        super().__init__(404, "ANNOTATION_EVENT_NOT_FOUND", f"事件不存在：{event_id}")


class AnnotationConflict(ApiError):
    def __init__(self, message: str) -> None:
        super().__init__(409, "ANNOTATION_CONFLICT", message)


class AnnotationInvalidTransition(ApiError):
    def __init__(self, message: str) -> None:
        super().__init__(400, "ANNOTATION_INVALID_TRANSITION", message)


class AnnotationModelNotFound(ApiError):
    def __init__(self, model_version: str) -> None:
        super().__init__(404, "ANNOTATION_MODEL_NOT_FOUND", f"模型版本不存在：{model_version}")


def error_content(code: str, message: str, field_errors: dict[str, str] | None = None) -> dict[str, Any]:
    return {
        "code": code,
        "message": message,
        "field_errors": field_errors or {},
    }


# 各路由统一挂载的错误响应文档，保证 OpenAPI 中 4xx/5xx 有明确结构与错误码。
ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {"model": ErrorResponse, "description": "参数校验失败（VALIDATION_ERROR）或业务参数非法（如 INVALID_DATE_RANGE）"},
    401: {"model": ErrorResponse, "description": "缺少或无效的访问令牌（AUTH_REQUIRED / INVALID_TOKEN / TOKEN_EXPIRED，启用认证时）"},
    403: {"model": ErrorResponse, "description": "角色权限不足（FORBIDDEN，启用认证时）"},
    404: {"model": ErrorResponse, "description": "目标数据不存在（如 MARKET_ASSET_NOT_FOUND / NEWS_NOT_FOUND）"},
    429: {"model": ErrorResponse, "description": "触发限流（RATE_LIMITED），响应头含 Retry-After 与 X-RateLimit-*"},
    500: {"model": ErrorResponse, "description": "服务器内部错误（INTERNAL_ERROR / DATABASE_ERROR）"},
}


def _validation_fields(errors: list[dict[str, Any]]) -> dict[str, str]:
    field_errors: dict[str, str] = {}
    for error in errors:
        location = error.get("loc", ())
        field = str(location[-1]) if location else "body"
        message = str(error.get("msg", "参数不合法"))
        if message.startswith("Value error, "):
            message = message.removeprefix("Value error, ")
        field_errors[field] = message
    return field_errors


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def handle_api_error(_: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=error_content(exc.code, exc.message, exc.field_errors),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_request_validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content=error_content(
                "VALIDATION_ERROR",
                "请求参数校验失败",
                _validation_fields(exc.errors()),
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        message = str(exc.detail)
        return JSONResponse(
            status_code=exc.status_code,
            content=error_content(f"HTTP_{exc.status_code}", message),
            headers=exc.headers,
        )

    @app.exception_handler(SQLAlchemyError)
    async def handle_database_error(_: Request, exc: SQLAlchemyError) -> JSONResponse:
        logger.exception("Database operation failed", exc_info=exc)
        return JSONResponse(
            status_code=500,
            content=error_content("DATABASE_ERROR", "数据库操作失败"),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled application error", exc_info=exc)
        return JSONResponse(
            status_code=500,
            content=error_content("INTERNAL_ERROR", "服务器内部错误"),
        )
