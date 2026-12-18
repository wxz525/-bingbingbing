import logging
import threading
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api import (
    annotation_router,
    calendar_router,
    futures_router,
    indicator_router,
    market_router,
    news_router,
    twitter_router,
    wechat_router,
)
from app.annotation.repository import AnnotationRepository
from app.annotation.service import AnnotationService
from app.auth import auth_router
from app.calendar_repository import CalendarRepository
from app.calendar_service import CalendarService
from app.config import get_settings
from app.errors import register_exception_handlers
from app.futures_turnover_repository import FuturesTurnoverRepository
from app.futures_turnover_service import FuturesTurnoverService
from app.indicator_repository import IndicatorRepository
from app.indicator_service import IndicatorService
from app.market_repository import MarketDataRepository
from app.market_service import MarketService
from app.news_repository import NewsIndexRepository, SummaryRepository
from app.news_service import NewsService
from app.pipeline.api import pipeline_router
from app.pipeline.store import PipelineStore
from app.pipeline.worker import PipelineWorker
from app.rate_limit import RateLimitMiddleware
from app.realtime import QuoteCache
from app.realtime import router as realtime_router
from app.security import parse_users, require_roles
from app.system import admin_router, health_router
from app.twitter_repository import TwitterRepository
from app.twitter_service import TwitterService
from app.wechat_repository import WechatRepository
from app.wechat_service import WechatService

# uvicorn 只配置自己的 logger（propagate=False），业务 logger 的 INFO 会被丢弃；
# 这里给 root 挂一个 handler，保证 features/regime/alerts/worker 各环节日志可见。
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")

logger = logging.getLogger(__name__)

API_DESCRIPTION = """
面向内部投研的行情与资讯数据服务。

**认证**：`AUTH_ENABLED=true` 时，除 `/health`、`/docs` 与 `/api/v1/auth/token` 外均需
`Authorization: Bearer <token>`；令牌通过 `POST /api/v1/auth/token` 获取。

**权限**：`viewer` 可读基础行情与资讯；`analyst` 额外可读 Twitter / 公众号原始舆情与研报正文；
`admin` 额外可访问 `/api/v1/admin/status`。

**限流**：按用户（JWT sub）或客户端 IP 的令牌桶计数，超限返回 429 与 `Retry-After`，
所有响应带 `X-RateLimit-Limit / Remaining / Reset`。

**实时行情**：`ws://<host>/api/v1/ws/market`，支持订阅、心跳与异动预警，
协议见项目 README 的「WebSocket 实时行情」。

**市场状态与预警**：后台 worker 默认每 60 s 自动评估最新一根 bar，识别市场状态并生成预警后落库，
同时通过上面的 WebSocket 以 `pipeline` 帧推送；`/api/v1/pipeline/*` 提供快照、预警列表与批量回放。

**错误结构**：所有 4xx/5xx 返回 `{code, message, field_errors}`，`code` 为稳定错误码。
"""

TAGS_METADATA = [
    {"name": "market", "description": "行情资产、时间序列、区间对比与排名、比值指标"},
    {"name": "news", "description": "新闻与研报摘要检索、情绪统计"},
    {"name": "futures", "description": "商品期货日成交额"},
    {"name": "economic-indicators", "description": "宏观经济指标序列"},
    {"name": "economic-calendar", "description": "经济日历事件"},
    {"name": "twitter", "description": "Twitter / 科技资讯（analyst 及以上）"},
    {"name": "wechat", "description": "公众号文章（analyst 及以上）"},
    {"name": "auth", "description": "JWT 登录与身份查询"},
    {"name": "system", "description": "存活探针"},
    {"name": "admin", "description": "数据与运行状态（admin）"},
    {"name": "realtime", "description": "WebSocket 实时行情（不在 OpenAPI 中展示，见 README）"},
    {"name": "pipeline", "description": "市场状态识别与风险预警流水线（任务、状态快照、预警、演示数据）"},
]


@asynccontextmanager
async def _lifespan(application: FastAPI):
    """应用生命周期：退出时停止流水线后台线程。"""
    yield
    worker = getattr(application.state, "pipeline_worker", None)
    if worker is not None:
        worker.stop()


def create_app() -> FastAPI:
    settings = get_settings()
    # 内部标注工具默认关闭：客户版 OpenAPI 不出现该 tag，路由也不注册
    internal_annotation_enabled = bool(getattr(settings, "internal_annotation_enabled", False))
    tags_metadata = list(TAGS_METADATA)
    if internal_annotation_enabled:
        tags_metadata.insert(
            5,
            {
                "name": "macro-annotation",
                "description": "内部工具：宏观事件人工标注、复核、模型训练与评估（analyst 标注、admin 复核/训练）",
            },
        )
    market_repository = MarketDataRepository(settings.market_db_path)
    news_repository = NewsIndexRepository(settings.news_csv_path, settings.news_index_path)
    summary_repository = SummaryRepository(settings.reports_db_path)
    futures_repository = FuturesTurnoverRepository(settings.futures_db_path)
    indicator_repository = IndicatorRepository(settings.indicator_db_path)
    calendar_repository = CalendarRepository(settings.calendar_db_path)
    annotation_repository = AnnotationRepository(settings.annotation_db_path)
    annotation_repository.init_schema()
    twitter_repository = TwitterRepository(settings.twitter_db_path)
    wechat_repository = WechatRepository(settings.wechat_db_path)

    application = FastAPI(
        title="Fund Archive API",
        version=__version__,
        description=API_DESCRIPTION,
        openapi_tags=tags_metadata,
        contact={"name": "Fund Archive", "url": "https://github.com/wxz525/-bingbingbing"},
        license_info={"name": "Internal Use Only"},
        lifespan=_lifespan,
    )

    # 限流在外层、CORS 在最外层，保证 429 响应同样携带跨域头。
    if bool(getattr(settings, "rate_limit_enabled", False)):
        application.add_middleware(
            RateLimitMiddleware,
            enabled=True,
            per_minute=int(getattr(settings, "rate_limit_per_minute", 120)),
            burst=int(getattr(settings, "rate_limit_burst", 30)),
        )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "OPTIONS"],
        allow_headers=["Content-Type", "Accept", "Authorization"],
    )

    application.state.settings = settings
    application.state.started_at = time.monotonic()
    application.state.ws_clients = 0
    raw_auth_users = str(getattr(settings, "auth_users", "") or "")
    application.state.auth_users = parse_users(raw_auth_users) if raw_auth_users.strip() else {}
    if bool(getattr(settings, "auth_enabled", False)):
        if not application.state.auth_users:
            logger.warning("认证已开启但 AUTH_USERS 未配置，所有登录请求都会失败")
        if not str(getattr(settings, "jwt_secret", "")).strip():
            logger.warning("认证已开启但 JWT_SECRET 未配置，请在 .env 中设置随机密钥")

    market_service = MarketService(market_repository)
    application.state.market_service = market_service
    application.state.news_service = NewsService(news_repository, summary_repository)
    application.state.futures_service = FuturesTurnoverService(futures_repository)
    application.state.indicator_service = IndicatorService(indicator_repository)
    application.state.calendar_service = CalendarService(calendar_repository)
    application.state.annotation_service = AnnotationService(
        annotation_repository, calendar_repository, news_repository, summary_repository
    )
    application.state.twitter_service = TwitterService(twitter_repository)
    application.state.wechat_service = WechatService(wechat_repository)
    application.state.quote_cache = QuoteCache(
        market_service, ttl_seconds=float(getattr(settings, "ws_cache_ttl_seconds", 300.0))
    )
    # 预热行情缓存，避免首个 WebSocket 订阅因全量加载阻塞十几秒。
    threading.Thread(
        target=application.state.quote_cache.warm, name="quote-cache-warm", daemon=True
    ).start()

    # ----- 市场状态 / 预警流水线：state.db（任务队列 + 状态 + 预警）+ 后台 worker -----
    pipeline_store = PipelineStore(settings.state_db_path)
    pipeline_ready = True
    try:
        pipeline_store.init_schema()
    except Exception:
        # 状态库不可写时关闭流水线（接口返回 503），避免 worker 反复空转报错
        pipeline_ready = False
        logger.exception("初始化流水线状态库失败，流水线已禁用：%s", settings.state_db_path)
    application.state.pipeline_store = pipeline_store if pipeline_ready else None
    application.state.pipeline_worker = None
    if pipeline_ready and bool(getattr(settings, "pipeline_enabled", True)):
        pipeline_worker = PipelineWorker(
            pipeline_store,
            settings.market_db_path,
            core_assets=getattr(settings, "pipeline_core_asset_list", None),
            poll_seconds=float(getattr(settings, "pipeline_worker_poll_seconds", 0.5)),
            max_attempts=int(getattr(settings, "pipeline_max_attempts", 3)),
            live_interval_seconds=float(getattr(settings, "pipeline_live_interval_seconds", 60.0)),
        )
        pipeline_worker.start()
        application.state.pipeline_worker = pipeline_worker

    application.include_router(health_router)
    application.include_router(auth_router)
    application.include_router(realtime_router)
    application.include_router(market_router)
    application.include_router(news_router)
    application.include_router(futures_router)
    application.include_router(indicator_router)
    application.include_router(calendar_router)
    # 内部标注路由仅在显式开启时注册（客户版默认不暴露）
    if internal_annotation_enabled:
        application.include_router(annotation_router)
    application.include_router(pipeline_router)
    # 原始舆情与公众号数据属于受限数据，需要 analyst 及以上角色。
    application.include_router(twitter_router, dependencies=[Depends(require_roles("analyst"))])
    application.include_router(wechat_router, dependencies=[Depends(require_roles("analyst"))])
    application.include_router(admin_router)
    register_exception_handlers(application)
    news_repository.start_background_build()
    return application


app = create_app()
