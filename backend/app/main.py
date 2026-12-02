from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import calendar_router, futures_router, indicator_router, market_router, news_router, twitter_router, wechat_router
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
from app.twitter_repository import TwitterRepository
from app.twitter_service import TwitterService
from app.wechat_repository import WechatRepository
from app.wechat_service import WechatService


def create_app() -> FastAPI:
    settings = get_settings()
    market_repository = MarketDataRepository(settings.market_data_path)
    news_repository = NewsIndexRepository(settings.news_csv_path, settings.news_index_path)
    summary_repository = SummaryRepository(settings.summary_data_path)
    futures_repository = FuturesTurnoverRepository(settings.futures_db_path)
    indicator_repository = IndicatorRepository(settings.indicator_db_path)
    calendar_repository = CalendarRepository(settings.calendar_db_path)
    twitter_repository = TwitterRepository(settings.twitter_db_path)
    wechat_repository = WechatRepository(settings.wechat_db_path)

    application = FastAPI(title="Fund Archive API", version="1.0.0")
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "OPTIONS"],
        allow_headers=["Content-Type", "Accept"],
    )
    application.state.market_service = MarketService(market_repository)
    application.state.news_service = NewsService(news_repository, summary_repository)
    application.state.futures_service = FuturesTurnoverService(futures_repository)
    application.state.indicator_service = IndicatorService(indicator_repository)
    application.state.calendar_service = CalendarService(calendar_repository)
    application.state.twitter_service = TwitterService(twitter_repository)
    application.state.wechat_service = WechatService(wechat_repository)
    application.include_router(market_router)
    application.include_router(news_router)
    application.include_router(futures_router)
    application.include_router(indicator_router)
    application.include_router(calendar_router)
    application.include_router(twitter_router)
    application.include_router(wechat_router)
    register_exception_handlers(application)
    news_repository.start_background_build()
    return application


app = create_app()
