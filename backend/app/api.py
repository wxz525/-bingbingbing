from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel

from app.annotation.capital_flow_repo import CapitalFlowRepository

from app.errors import ERROR_RESPONSES, ApiError
from app.schemas import (
    AnnotationDetailResponse,
    AnnotationEventListResponse,
    AnnotationModelRun,
    AnnotationPeerRequest,
    AnnotationSaveRequest,
    AnnotationSpecResponse,
    AnnotationStatsResponse,
    CalendarEventsResponse,
    FuturesTurnoverDetailResponse,
    FuturesTurnoverListResponse,
    IndicatorListResponse,
    IndicatorSeriesResponse,
    MarketAssetListResponse,
    MarketCompareResponse,
    MarketIndicatorListResponse,
    MarketIndicatorResponse,
    MarketRankingResponse,
    MarketSeriesResponse,
    NewsDetailResponse,
    NewsListResponse,
    NewsMetaResponse,
    SentimentOverviewResponse,
    SentimentSeriesResponse,
    SummaryDetailResponse,
    SummaryListResponse,
    TwitterPostsResponse,
    WechatArticlesResponse,
)
from app.security import AuthUser, require_roles

market_router = APIRouter(prefix="/api/v1/market", tags=["market"], responses=ERROR_RESPONSES)

news_router = APIRouter(prefix="/api/v1", tags=["news"], responses=ERROR_RESPONSES)

futures_router = APIRouter(prefix="/api/v1/futures", tags=["futures"], responses=ERROR_RESPONSES)

indicator_router = APIRouter(
    prefix="/api/v1/economic-indicators", tags=["economic-indicators"], responses=ERROR_RESPONSES
)

calendar_router = APIRouter(
    prefix="/api/v1/economic-calendar", tags=["economic-calendar"], responses=ERROR_RESPONSES
)

twitter_router = APIRouter(prefix="/api/v1/twitter", tags=["twitter"], responses=ERROR_RESPONSES)

wechat_router = APIRouter(prefix="/api/v1/wechat", tags=["wechat"], responses=ERROR_RESPONSES)

def require_internal_annotation(request: Request) -> None:
    """内部标注工具总开关：关闭时所有标注 API 一律 404，避免对客户暴露存在性。

    该依赖挂在 router 级，先于角色校验执行；即使路由被误挂载，
    客户侧也无法通过降级调用访问内部接口。
    """
    settings = getattr(request.app.state, "settings", None)
    if not bool(getattr(settings, "internal_annotation_enabled", False)):
        raise ApiError(404, "INTERNAL_FEATURE_DISABLED", "内部标注工具未启用")


annotation_router = APIRouter(
    prefix="/api/v1/macro-annotation",
    tags=["macro-annotation"],
    responses=ERROR_RESPONSES,
    dependencies=[Depends(require_internal_annotation)],
)


def _annotation_service(request: Request):
    service = getattr(request.app.state, "annotation_service", None)
    if service is None:
        raise ApiError(503, "ANNOTATION_DISABLED", "宏观事件标注服务未启用")
    return service


def _market_service(request: Request):
    return request.app.state.market_service


def _news_service(request: Request):
    return request.app.state.news_service


def _futures_service(request: Request):
    return request.app.state.futures_service


def _indicator_service(request: Request):
    return request.app.state.indicator_service


def _calendar_service(request: Request):
    return request.app.state.calendar_service


def _twitter_service(request: Request):
    return request.app.state.twitter_service


def _wechat_service(request: Request):
    return request.app.state.wechat_service


@market_router.get("/assets", response_model=MarketAssetListResponse)
def list_market_assets(request: Request) -> MarketAssetListResponse:
    return _market_service(request).list_assets()


@market_router.get("/series/{name}", response_model=MarketSeriesResponse)
def get_market_series(request: Request, name: str) -> MarketSeriesResponse:
    return _market_service(request).get_series(name)


@market_router.get("/compare", response_model=MarketCompareResponse)
def market_compare(
    request: Request,
    names: str = Query(..., min_length=1),
    days: int | None = Query(default=None, ge=20, le=11000),
) -> MarketCompareResponse:
    name_list = [item.strip() for item in names.split(",") if item.strip()]
    return _market_service(request).get_compare(name_list, days)


@market_router.get("/ranking", response_model=MarketRankingResponse)
def market_ranking(
    request: Request,
    days: int | None = Query(default=None, ge=20, le=11000),
) -> MarketRankingResponse:
    return _market_service(request).get_ranking(days)


@market_router.get("/indicators", response_model=MarketIndicatorListResponse)
def market_indicators(
    request: Request,
    days: int | None = Query(default=None, ge=20, le=11000),
) -> MarketIndicatorListResponse:
    return _market_service(request).list_indicators(days)


@market_router.get("/indicators/{key}", response_model=MarketIndicatorResponse)
def market_indicator(
    request: Request,
    key: str,
    days: int | None = Query(default=None, ge=20, le=11000),
) -> MarketIndicatorResponse:
    return _market_service(request).get_indicator(key, days)


@news_router.get("/news/meta", response_model=NewsMetaResponse)
def get_news_meta(request: Request) -> NewsMetaResponse:
    return _news_service(request).get_meta()


@news_router.get("/news", response_model=NewsListResponse)
def list_news(
    request: Request,
    q: str | None = Query(default=None, max_length=100),
    start: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    topics: str | None = Query(default=None),
    level: str | None = Query(default=None),
    sentiment: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> NewsListResponse:
    topic_list = [t.strip() for t in topics.split(",") if t.strip()] if topics else []
    return _news_service(request).list_news(q, start, end, topic_list, level, sentiment, page, page_size)


@news_router.get("/news/{news_id}", response_model=NewsDetailResponse)
def get_news(request: Request, news_id: str) -> NewsDetailResponse:
    return _news_service(request).get_news(news_id)


@news_router.get("/summaries", response_model=SummaryListResponse)
def list_summaries(
    request: Request,
    q: str | None = Query(default=None, max_length=100),
    topics: str | None = Query(default=None),
    level: str | None = Query(default=None),
    sentiment: str | None = Query(default=None),
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> SummaryListResponse:
    topic_list = [t.strip() for t in (topics or "").split(",") if t.strip()]
    return _news_service(request).list_summaries(
        q,
        topic_list or None,
        level,
        sentiment,
        start,
        end,
        page,
        page_size,
    )


@news_router.get(
    "/summaries/{name}",
    response_model=SummaryDetailResponse,
    dependencies=[Depends(require_roles("analyst"))],
)
def get_summary(request: Request, name: str) -> SummaryDetailResponse:
    return _news_service(request).get_summary(name)


@news_router.get("/sentiment/overview", response_model=SentimentOverviewResponse)
def sentiment_overview(request: Request) -> SentimentOverviewResponse:
    return _news_service(request).sentiment_overview()


@news_router.get("/sentiment/series", response_model=SentimentSeriesResponse)
def sentiment_series(
    request: Request,
    topic: str = Query(..., min_length=1, max_length=40),
    start: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    bucket: str = Query(default="week", pattern="^(day|week)$"),
) -> SentimentSeriesResponse:
    return _news_service(request).sentiment_series(topic, start, end, bucket)


@futures_router.get("/turnover", response_model=FuturesTurnoverListResponse)
def list_futures_turnover(
    request: Request,
    start: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    limit: int | None = Query(default=None, ge=1, le=10000),
    offset: int = Query(default=0, ge=0),
) -> FuturesTurnoverListResponse:
    return _futures_service(request).list_turnover(start, end, limit, offset)


@futures_router.get("/turnover/{trade_date}", response_model=FuturesTurnoverDetailResponse)
def get_futures_turnover(request: Request, trade_date: date) -> FuturesTurnoverDetailResponse:
    return _futures_service(request).get_turnover(trade_date.isoformat())


@indicator_router.get("", response_model=IndicatorListResponse)
def list_indicators(
    request: Request,
    limit: int | None = Query(default=None, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> IndicatorListResponse:
    return _indicator_service(request).list_indicators(limit, offset)


@indicator_router.get("/{indicator_id}/series", response_model=IndicatorSeriesResponse)
def get_indicator_series(
    request: Request,
    indicator_id: int,
    start: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    limit: int | None = Query(default=None, ge=1, le=100000),
    offset: int = Query(default=0, ge=0),
) -> IndicatorSeriesResponse:
    return _indicator_service(request).get_series(indicator_id, start, end, limit, offset)


@calendar_router.get("/events", response_model=CalendarEventsResponse)
def list_calendar_events(
    request: Request,
    start: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    home_country: int | None = Query(default=None),
    indicator: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> CalendarEventsResponse:
    if start and end and start > end:
        raise ApiError(400, "INVALID_DATE_RANGE", "开始日期不能晚于结束日期")
    return _calendar_service(request).query_events(start, end, home_country, indicator, limit, offset)


@twitter_router.get("/posts", response_model=TwitterPostsResponse)
def list_twitter_posts(
    request: Request,
    start: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    keyword: str | None = Query(default=None, max_length=100),
    tweet_type: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> TwitterPostsResponse:
    if start and end and start > end:
        raise ApiError(400, "INVALID_DATE_RANGE", "开始日期不能晚于结束日期")
    return _twitter_service(request).query_posts(start, end, keyword, tweet_type, limit, offset)


@wechat_router.get("/articles", response_model=WechatArticlesResponse)
def list_wechat_articles(
    request: Request,
    start: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    related_party: str | None = Query(default=None),
    title: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> WechatArticlesResponse:
    if start and end and start > end:
        raise ApiError(400, "INVALID_DATE_RANGE", "开始日期不能晚于结束日期")
    return _wechat_service(request).query_articles(start, end, related_party, title, limit, offset)


# ---------------------------------------------------------------------------
# 宏观事件人工标注
# ---------------------------------------------------------------------------
@annotation_router.get("/spec", response_model=AnnotationSpecResponse)
def annotation_spec(
    request: Request,
    user: AuthUser | None = Depends(require_roles("analyst", "admin")),
) -> AnnotationSpecResponse:
    return AnnotationSpecResponse(**_annotation_service(request).spec())


@annotation_router.get("/events", response_model=AnnotationEventListResponse)
def list_annotation_events(
    request: Request,
    start: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    event_type: str | None = Query(default=None),
    status: str | None = Query(default=None),
    keyword: str | None = Query(default=None, max_length=100),
    importance: str | None = Query(default=None),
    assignee: str | None = Query(default=None, max_length=64),
    has_label: bool | None = Query(default=None),
    country: int | None = Query(default=None, ge=0),
    source_type: str = Query(default="calendar", pattern=r"^(calendar|news|summary)$"),
    curated: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: AuthUser | None = Depends(require_roles("analyst", "admin")),
) -> AnnotationEventListResponse:
    if start and end and start > end:
        raise ApiError(400, "INVALID_DATE_RANGE", "开始日期不能晚于结束日期")
    result = _annotation_service(request).list_events(
        start=start, end=end, event_type=event_type, status=status,
        keyword=keyword, importance=importance, assignee=assignee,
        has_label=has_label, country=country, source_type=source_type,
        curated=curated, limit=limit, offset=offset,
    )
    return AnnotationEventListResponse(**result)


@annotation_router.post("/news-sample/refresh")
def refresh_news_sample(
    request: Request,
    user: AuthUser | None = Depends(require_roles("admin")),
) -> dict:
    """重新生成类型均衡的精选资讯集（10 类 × 10 条，来自真实新闻库）。"""
    return _annotation_service(request).refresh_news_sample()


@annotation_router.get("/events/{event_id}", response_model=AnnotationDetailResponse)
def get_annotation_event(
    request: Request, event_id: str,
    user: AuthUser | None = Depends(require_roles("analyst", "admin")),
) -> AnnotationDetailResponse:
    detail = _annotation_service(request).get_event_detail(event_id)
    return AnnotationDetailResponse(**detail)


@annotation_router.post("/events/{event_id}/suggest")
def suggest_annotation(
    request: Request, event_id: str,
    user: AuthUser | None = Depends(require_roles("analyst", "admin")),
) -> dict:
    """生成规则建议，仅写入预测表，不修改人工标签。"""
    return _annotation_service(request).suggest(event_id)


@annotation_router.post("/events/{event_id}/predict")
def predict_annotation(
    request: Request,
    event_id: str,
    model_version: str | None = Query(default=None, max_length=64),
    user: AuthUser | None = Depends(require_roles("analyst", "admin")),
) -> dict:
    """用已启用（或指定）训练模型生成候选建议，仅写入预测表。"""
    return _annotation_service(request).predict_with_model(event_id, model_version=model_version)


@annotation_router.post("/events/{event_id}/claim")
def claim_annotation_event(
    request: Request,
    event_id: str,
    allow_takeover: bool = Query(default=False),
    user: AuthUser | None = Depends(require_roles("analyst", "admin")),
):
    """领取标注任务；已被他人领取时返回 409，避免重复劳动。"""
    actor = user.username if user else "anonymous"
    return _annotation_service(request).claim(
        event_id, actor=actor, allow_takeover=allow_takeover,
    )


@annotation_router.post("/events/{event_id}/release")
def release_annotation_event(
    request: Request,
    event_id: str,
    note: str | None = Query(default=None, max_length=200),
    user: AuthUser | None = Depends(require_roles("analyst", "admin")),
):
    actor = user.username if user else "anonymous"
    return _annotation_service(request).release_claim(event_id, actor=actor, note=note)


@annotation_router.post("/events/{event_id}/peer")
def submit_peer_annotation(
    request: Request,
    event_id: str,
    payload: AnnotationPeerRequest,
    user: AuthUser | None = Depends(require_roles("analyst", "admin")),
):
    """第二标注者独立提交，用于双人分歧比对，不改变主标注状态。"""
    annotator = user.username if user else "anonymous"
    return _annotation_service(request).submit_peer(
        event_id, annotator=annotator, label=payload.label.model_dump(),
    )


@annotation_router.put("/events/{event_id}/annotation")
def save_annotation(
    request: Request,
    event_id: str,
    payload: AnnotationSaveRequest,
    user: AuthUser | None = Depends(require_roles("analyst", "admin")),
):
    actor = user.username if user else "anonymous"
    return _annotation_service(request).save_annotation(
        event_id=event_id,
        label=payload.label.model_dump(),
        action=payload.action,
        expected_version=payload.expected_version,
        note=payload.note,
        actor=actor,
    )


@annotation_router.post("/events/{event_id}/review")
def review_annotation(
    request: Request,
    event_id: str,
    payload: AnnotationSaveRequest,
    user: AuthUser | None = Depends(require_roles("admin")),
):
    """复核：confirm / reject / revise。仅 admin 可执行。"""
    actor = user.username if user else "anonymous"
    return _annotation_service(request).save_annotation(
        event_id=event_id,
        label=payload.label.model_dump(),
        action=payload.action,
        expected_version=payload.expected_version,
        note=payload.note,
        actor=actor,
    )


@annotation_router.get("/stats", response_model=AnnotationStatsResponse)
def annotation_stats(
    request: Request,
    user: AuthUser | None = Depends(require_roles("analyst", "admin")),
) -> AnnotationStatsResponse:
    return AnnotationStatsResponse(**_annotation_service(request).stats())


@annotation_router.get("/assignments")
def list_assignments(
    request: Request,
    assignee: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: AuthUser | None = Depends(require_roles("analyst", "admin")),
) -> dict:
    """查看任务分配/领取情况。"""
    return _annotation_service(request).list_assignments(
        assignee=assignee, limit=limit, offset=offset,
    )


@annotation_router.get("/agreement")
def annotation_agreement(
    request: Request,
    user: AuthUser | None = Depends(require_roles("admin")),
) -> dict:
    """标注者间一致性：原始一致率 + Cohen's kappa（含参与样本量）。"""
    return _annotation_service(request).agreement()


@annotation_router.get("/labels/distribution")
def annotation_distribution(
    request: Request,
    only_confirmed: bool = Query(default=True),
    user: AuthUser | None = Depends(require_roles("analyst", "admin")),
) -> dict:
    """各标签分布（默认只看已确认样本）。"""
    return _annotation_service(request).label_distribution(only_confirmed=only_confirmed)


@annotation_router.get("/quality/sample")
def annotation_quality_sample(
    request: Request,
    size: int = Query(default=20, ge=1, le=200),
    priorities: str = Query(default="low_confidence,conflict,rare_label,high_importance"),
    seed: int = Query(default=20260101),
    user: AuthUser | None = Depends(require_roles("admin")),
) -> dict:
    """人工质检抽样：优先低置信度、双人分歧、规则冲突、稀有标签与高重要性事件。"""
    return _annotation_service(request).quality_sample(
        size=size, ratios=priorities, seed=seed,
    )


@annotation_router.get("/export")
def export_annotations(
    request: Request,
    fmt: str = Query(default="csv", pattern=r"^(csv|json)$"),
    status: str | None = Query(default=None),
    user: AuthUser | None = Depends(require_roles("admin")),
) -> Response:
    """导出人工标注数据（CSV/JSON），用于人工复核与后续训练。"""
    filename, content, media_type = _annotation_service(request).export(fmt=fmt, status=status)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@annotation_router.post("/models/train", response_model=AnnotationModelRun)
def train_model(
    request: Request,
    user: AuthUser | None = Depends(require_roles("admin")),
) -> AnnotationModelRun:
    """仅使用已确认样本训练；训练不自动覆盖任何已确认标签。"""
    actor = user.username if user else "anonymous"
    run = _annotation_service(request).train(actor=actor)
    return AnnotationModelRun(**run)


@annotation_router.get("/models/runs", response_model=list[AnnotationModelRun])
def list_model_runs(
    request: Request,
    user: AuthUser | None = Depends(require_roles("analyst", "admin")),
) -> list[AnnotationModelRun]:
    return [AnnotationModelRun(**r) for r in _annotation_service(request).list_model_runs()]


@annotation_router.get("/models/active", response_model=AnnotationModelRun | None)
def active_model(
    request: Request,
    user: AuthUser | None = Depends(require_roles("analyst", "admin")),
) -> AnnotationModelRun | None:
    run = _annotation_service(request).get_active_model()
    return AnnotationModelRun(**run) if run else None


@annotation_router.get("/models/compare")
def compare_models(
    request: Request,
    model_version: str = Query(..., max_length=64),
    baseline_version: str = Query(..., max_length=64),
    user: AuthUser | None = Depends(require_roles("analyst", "admin")),
) -> dict:
    """比较两个模型版本在各训练目标上的主指标。"""
    return _annotation_service(request).compare_models(model_version, baseline_version)


@annotation_router.get("/models/{model_version}")
def get_model_run(
    request: Request, model_version: str,
    user: AuthUser | None = Depends(require_roles("analyst", "admin")),
) -> dict:
    return _annotation_service(request).get_model_run(model_version)


@annotation_router.get("/models/{model_version}/errors")
def model_errors(
    request: Request,
    model_version: str,
    limit: int = Query(default=50, ge=1, le=200),
    user: AuthUser | None = Depends(require_roles("analyst", "admin")),
) -> dict:
    """模型错误样本复盘：按目标返回测试集中的错分样本。"""
    return _annotation_service(request).model_errors(model_version, limit=limit)


@annotation_router.post("/models/{model_version}/activate")
def activate_model(
    request: Request,
    model_version: str,
    user: AuthUser | None = Depends(require_roles("admin")),
):
    """人工显式将某次训练设为当前建议模型，保留回滚能力。"""
    actor = user.username if user else "anonymous"
    return _annotation_service(request).activate_model(model_version, actor=actor)


# ---------- 资金流原文（内部只读） ----------
class CapitalFlowListItem(BaseModel):
    name: str
    date: str
    institution: str
    title: str
    topics: list[str]
    market_level: str | None = None
    sentiment: str | None = None
    preview: str = ""  # 正文前 200 字摘要


class CapitalFlowListResponse(BaseModel):
    items: list[CapitalFlowListItem]
    total: int


@annotation_router.get("/capital-flow", response_model=CapitalFlowListResponse)
def list_capital_flow(
    keyword: str | None = Query(default=None),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _: Any = Depends(require_roles("analyst", "admin")),
):
    repo = CapitalFlowRepository.instance()
    items, total = repo.list(keyword=keyword, start_date=start_date, end_date=end_date, page=page, page_size=page_size)
    return CapitalFlowListResponse(
        items=[
            CapitalFlowListItem(
                name=i.name, date=i.date, institution=i.institution, title=i.title,
                topics=i.topics, market_level=i.market_level, sentiment=i.sentiment,
                preview=i.content[:200].replace("\n", " ").strip(),
            )
            for i in items
        ],
        total=total,
    )


@annotation_router.get("/capital-flow/nearby")
def nearby_capital_flow(
    date: str = Query(..., description="YYYY-MM-DD"),
    days: int = Query(default=7, ge=0, le=30),
    limit: int = Query(default=5, ge=1, le=20),
    _: Any = Depends(require_roles("analyst", "admin")),
):
    """按事件日期找附近的资金流原文，用于详情抽屉联动。"""
    repo = CapitalFlowRepository.instance()
    items = repo.nearby(date, days=days, limit=limit)
    return [
        {
            "name": i.name, "date": i.date, "institution": i.institution, "title": i.title,
            "topics": i.topics, "sentiment": i.sentiment,
        }
        for i in items
    ]


@annotation_router.get("/capital-flow/{name:path}")
def get_capital_flow(
    name: str,
    _: Any = Depends(require_roles("analyst", "admin")),
):
    repo = CapitalFlowRepository.instance()
    item = repo.get(name)
    if not item:
        raise ApiError(404, "CAPITAL_FLOW_NOT_FOUND", f"资金流摘要不存在: {name}")
    # content 直接返回 Markdown 原文（前端可自行渲染）
    return {
        "name": item.name, "date": item.date, "institution": item.institution,
        "title": item.title, "content": item.content,
        "topics": item.topics, "market_level": item.market_level, "sentiment": item.sentiment,
    }
