from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, Response


from app.errors import ERROR_RESPONSES, ApiError
from app.schemas import (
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
def get_market_series(
    request: Request,
    name: str,
    as_of: str | None = Query(
        default=None,
        description="历史分析截止时刻（北京时间）。给出后只返回当日收盘后已可用的点位",
    ),
) -> MarketSeriesResponse:
    return _market_service(request).get_series(name, as_of)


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
    as_of: str | None = Query(
        default=None,
        description="历史分析截止时刻（北京时间，可只给日期）。给出后仅返回 available_at <= as_of 的新闻",
    ),
) -> NewsListResponse:
    topic_list = [t.strip() for t in topics.split(",") if t.strip()] if topics else []
    return _news_service(request).list_news(
        q, start, end, topic_list, level, sentiment, page, page_size, as_of
    )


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
    as_of: str | None = Query(
        default=None,
        description="历史分析截止时刻（北京时间）。给出后只返回在该时刻之前已可用的研报",
    ),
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
        as_of,
    )


@news_router.get(
    "/summaries/{name}",
    response_model=SummaryDetailResponse,
    dependencies=[Depends(require_roles("analyst"))],
)
def get_summary(request: Request, name: str) -> SummaryDetailResponse:
    return _news_service(request).get_summary(name)


@news_router.get("/sentiment/overview", response_model=SentimentOverviewResponse)
def sentiment_overview(
    request: Request,
    as_of: str | None = Query(
        default=None,
        description="历史分析截止时刻（北京时间）。给出后先按 available_at 过滤再聚合",
    ),
) -> SentimentOverviewResponse:
    return _news_service(request).sentiment_overview(as_of)


@news_router.get("/sentiment/series", response_model=SentimentSeriesResponse)
def sentiment_series(
    request: Request,
    topic: str = Query(..., min_length=1, max_length=40),
    start: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    bucket: str = Query(default="week", pattern="^(day|week)$"),
    as_of: str | None = Query(
        default=None,
        description="历史分析截止时刻（北京时间）。给出后先按 available_at 过滤再聚合",
    ),
) -> SentimentSeriesResponse:
    return _news_service(request).sentiment_series(topic, start, end, bucket, as_of)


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
