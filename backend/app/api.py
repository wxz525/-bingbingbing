from datetime import date

from fastapi import APIRouter, Query, Request

from app.schemas import (
    FuturesTurnoverDetailResponse,
    FuturesTurnoverListResponse,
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
)

market_router = APIRouter(prefix="/api/v1/market", tags=["market"])

news_router = APIRouter(prefix="/api/v1", tags=["news"])

futures_router = APIRouter(prefix="/api/v1/futures", tags=["futures"])


def _market_service(request: Request):
    return request.app.state.market_service


def _news_service(request: Request):
    return request.app.state.news_service


def _futures_service(request: Request):
    return request.app.state.futures_service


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
    topic: str | None = Query(default=None),
    level: str | None = Query(default=None),
    sentiment: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> SummaryListResponse:
    return _news_service(request).list_summaries(q, topic, level, sentiment, page, page_size)


@news_router.get("/summaries/{name}", response_model=SummaryDetailResponse)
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
