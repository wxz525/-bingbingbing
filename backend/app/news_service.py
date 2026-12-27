from datetime import date
from typing import Any

from app.errors import InvalidAsOf, NewsNotFound, SummaryNotFound
from app.news_repository import NewsIndexRepository, SummaryRepository
from app.schemas import (
    NewsDetailResponse,
    NewsListItem,
    NewsListResponse,
    NewsMetaResponse,
    SentimentOverviewResponse,
    SentimentPoint,
    SentimentSeriesResponse,
    SentimentSummaryPoint,
    SentimentTopicOverview,
    SummaryDetailResponse,
    SummaryListItem,
    SummaryListResponse,
)
from app.time_policy import parse_as_of
from app.time_utils import TimeParseError, beijing_text, utc_iso


def _to_date(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _news_item(payload: dict[str, Any]) -> NewsListItem:
    published_at = payload.get("published_at")
    available_at = payload.get("available_at")
    return NewsListItem(
        id=str(payload["id"]),
        date=_to_date(payload.get("date")),
        title=str(payload["title"]),
        source=payload.get("source"),
        stocks=[str(code) for code in payload.get("stocks", [])],
        topics=list(payload.get("topics", [])),
        market_level=payload.get("market_level"),
        sentiment=payload.get("sentiment"),
        published_at=published_at,
        published_at_beijing=beijing_text(published_at),
        available_at=available_at,
        available_at_beijing=beijing_text(available_at),
        time_precision=payload.get("time_precision"),
        availability_basis=payload.get("availability_basis"),
    )


def _as_of_param(value: str | None) -> str | None:
    """把请求参数里的 as_of 统一折算成 UTC 存储文本。

    未传参数时返回 None（普通浏览维持原行为）；
    传了但无法解析时抛 422，绝不退化成“不过滤”。
    """
    try:
        moment = parse_as_of(value)
    except TimeParseError as exc:
        raise InvalidAsOf(exc.reason) from exc
    return utc_iso(moment) if moment else None


def _summary_item(payload: dict[str, Any]) -> SummaryListItem:
    return SummaryListItem(
        name=str(payload["name"]),
        date=_to_date(payload.get("date")),
        institution=payload.get("institution"),
        title=str(payload["title"]),
        topics=list(payload.get("topics", [])),
        market_level=payload.get("market_level"),
        sentiment=payload.get("sentiment"),
        available_at=payload.get("available_at"),
        available_at_beijing=beijing_text(payload.get("available_at")),
        time_precision=payload.get("time_precision"),
        availability_basis=payload.get("availability_basis"),
    )


class NewsService:
    def __init__(self, news: NewsIndexRepository, summaries: SummaryRepository) -> None:
        self._news = news
        self._summaries = summaries

    def list_news(
        self,
        keyword: str | None,
        start_date: str | None,
        end_date: str | None,
        topics: list[str],
        level: str | None,
        sentiment: str | None,
        page: int,
        page_size: int,
        as_of: str | None = None,
    ) -> NewsListResponse:
        normalized = keyword.strip() if keyword else None
        rows, total = self._news.list_news(
            normalized or None,
            start_date or None,
            end_date or None,
            topics,
            level or None,
            sentiment or None,
            page,
            page_size,
            _as_of_param(as_of),
        )
        snapshot = self._news.status_snapshot()
        return NewsListResponse(
            items=[_news_item(row) for row in rows],
            page=page,
            page_size=page_size,
            total=total,
            indexing=snapshot["status"] == "building",
            indexed_rows=int(snapshot["indexed_rows"]),
        )

    def get_news(self, news_id: str) -> NewsDetailResponse:
        row = self._news.get_news(news_id.strip())
        if row is None:
            raise NewsNotFound()
        item = _news_item(row)
        return NewsDetailResponse(
            **item.model_dump(),
            content=str(row["content"]),
            source_collected_at=row.get("source_collected_at"),
            source_collected_at_beijing=beijing_text(row.get("source_collected_at")),
            ingested_at=row.get("ingested_at"),
        )

    def get_meta(self) -> NewsMetaResponse:
        payload = self._news.meta()
        return NewsMetaResponse(
            total=int(payload["total"]),
            min_date=_to_date(payload.get("min_date")),
            max_date=_to_date(payload.get("max_date")),
            source_count=int(payload["source_count"]),
            status=str(payload["status"]),
            indexed_rows=int(payload["indexed_rows"]),
            cache_ready=bool(payload["cache_ready"]),
            min_available_at=payload.get("min_available_at"),
            max_available_at=payload.get("max_available_at"),
            precision_counts=payload.get("precision_counts") or {},
            time_quality=payload.get("time_quality"),
            time_policy=payload.get("time_policy"),
        )

    def list_summaries(
        self,
        keyword: str | None,
        topics: list[str] | None,
        level: str | None,
        sentiment: str | None,
        start_date: str | None,
        end_date: str | None,
        page: int,
        page_size: int,
        as_of: str | None = None,
    ) -> SummaryListResponse:
        normalized = keyword.strip() if keyword else None
        rows, total = self._summaries.list_summaries(
            normalized or None,
            topics or [],
            level or None,
            sentiment or None,
            start_date or None,
            end_date or None,
            page,
            page_size,
            _as_of_param(as_of),
        )
        return SummaryListResponse(
            items=[_summary_item(row) for row in rows],
            page=page,
            page_size=page_size,
            total=total,
        )

    def get_summary(self, name: str) -> SummaryDetailResponse:
        row = self._summaries.get_summary(name.strip())
        if row is None:
            raise SummaryNotFound()
        item = _summary_item(row)
        return SummaryDetailResponse(**item.model_dump(), content=str(row["content"]))

    def sentiment_overview(self, as_of: str | None = None) -> SentimentOverviewResponse:
        """全量主题情绪概览：新闻（SQLite 聚合）+ 资金流摘要（标签过滤）。

        给出 ``as_of`` 时按可用时间过滤后再聚合（历史口径）。
        """
        cutoff = _as_of_param(as_of)
        news_rows = self._news.sentiment_topic_overview(cutoff)
        summary_stats: dict[str, dict[str, int]] = {}
        for item in self._summaries.items_matching(None, None, None):
            sentiment = item.get("sentiment")
            if sentiment not in ("bullish", "bearish", "neutral"):
                sentiment = "neutral"
            for key in set(item.get("topics", [])):
                stats = summary_stats.setdefault(
                    key, {"total": 0, "bullish": 0, "bearish": 0, "neutral": 0}
                )
                stats["total"] += 1
                stats[sentiment] += 1

        topics = []
        for row in news_rows:
            key = row["topic"]
            summary = summary_stats.get(
                key, {"total": 0, "bullish": 0, "bearish": 0, "neutral": 0}
            )
            topics.append(
                SentimentTopicOverview(
                    topic=key,
                    news_total=int(row["total"]),
                    news_bullish=int(row["bullish"]),
                    news_bearish=int(row["bearish"]),
                    news_neutral=int(row["neutral"]),
                    summary_total=summary["total"],
                    summary_bullish=summary["bullish"],
                    summary_bearish=summary["bearish"],
                    summary_neutral=summary["neutral"],
                )
            )
        return SentimentOverviewResponse(topics=topics)

    def sentiment_series(
        self,
        topic: str,
        start_date: str | None,
        end_date: str | None,
        bucket: str,
        as_of: str | None = None,
    ) -> SentimentSeriesResponse:
        """主题情绪走势：按日/周聚合新闻情绪，并叠加该主题的资金流摘要观点。

        ``as_of`` 存在时先按 ``available_at`` 过滤再聚合，保证盘后新闻不会被算进盘中结论。
        """
        normalized = topic.strip()
        cutoff = _as_of_param(as_of)
        rows = self._news.sentiment_series(normalized, start_date, end_date, bucket, cutoff)
        points = []
        for row in rows:
            bullish, bearish = int(row["bullish"]), int(row["bearish"])
            directional = bullish + bearish
            score = (bullish - bearish) / directional if directional else 0.0
            points.append(
                SentimentPoint(
                    date=str(row["date"]),
                    bullish=bullish,
                    bearish=bearish,
                    neutral=int(row["neutral"]),
                    total=int(row["total"]),
                    score=round(score, 4),
                )
            )
        summaries = [
            SentimentSummaryPoint(
                name=str(item["name"]),
                date=_to_date(item.get("date")),
                institution=item.get("institution"),
                title=str(item["title"]),
                sentiment=item.get("sentiment"),
            )
            for item in self._summaries.items_matching(normalized, start_date, end_date, cutoff)
        ]
        return SentimentSeriesResponse(
            topic=normalized,
            bucket=bucket,
            points=points,
            summaries=summaries,
            as_of=cutoff,
        )
