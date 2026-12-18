from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field


class MarketAssetInfo(BaseModel):
    name: str
    category: str
    wind_code: str | None = None
    field: str
    start_date: date
    end_date: date
    row_count: int


class MarketAssetListResponse(BaseModel):
    items: list[MarketAssetInfo]


class MarketSeriesResponse(BaseModel):
    name: str
    category: str
    wind_code: str | None = None
    field: str
    start_date: date
    end_date: date
    points: list[tuple[str, float]]


class MarketCompareSeries(BaseModel):
    name: str
    category: str
    base_date: date
    base_value: float
    latest_value: float
    total_return: float
    values: list[float | None]


class MarketCompareResponse(BaseModel):
    days: int | None = None
    start_date: date | None = None
    end_date: date | None = None
    dates: list[str]
    items: list[MarketCompareSeries]


class MarketRankingItem(BaseModel):
    name: str
    category: str
    start_date: date
    end_date: date
    start_value: float
    end_value: float
    return_rate: float
    sample_count: int


class MarketRankingResponse(BaseModel):
    days: int | None = None
    start_date: date | None = None
    end_date: date | None = None
    items: list[MarketRankingItem]


class MarketIndicatorSummary(BaseModel):
    key: str
    name: str
    kind: str
    unit: str
    description: str
    latest: float
    latest_date: date
    change: float
    change_pct: float | None = None
    point_count: int


class MarketIndicatorListResponse(BaseModel):
    days: int | None = None
    items: list[MarketIndicatorSummary]


class MarketIndicatorResponse(BaseModel):
    key: str
    name: str
    kind: str
    unit: str
    description: str
    start_date: date
    end_date: date
    latest: float
    change: float
    min_value: float
    max_value: float
    points: list[tuple[str, float]]


class NewsListItem(BaseModel):
    id: str
    date: date | None
    title: str
    source: str | None = None
    stocks: list[str] = []
    topics: list[str] = []
    market_level: str | None = None
    sentiment: str | None = None


class NewsListResponse(BaseModel):
    items: list[NewsListItem]
    page: int
    page_size: int
    total: int
    indexing: bool = False
    indexed_rows: int = 0


class NewsDetailResponse(NewsListItem):
    content: str


class NewsMetaResponse(BaseModel):
    total: int
    min_date: date | None = None
    max_date: date | None = None
    source_count: int
    status: str
    indexed_rows: int
    cache_ready: bool


class SummaryListItem(BaseModel):
    name: str
    date: date | None
    institution: str | None = None
    title: str
    topics: list[str] = []
    market_level: str | None = None
    sentiment: str | None = None


class SummaryListResponse(BaseModel):
    items: list[SummaryListItem]
    page: int
    page_size: int
    total: int


class SummaryDetailResponse(SummaryListItem):
    content: str


class SentimentTopicOverview(BaseModel):
    topic: str
    news_total: int
    news_bullish: int
    news_bearish: int
    news_neutral: int
    summary_total: int
    summary_bullish: int
    summary_bearish: int
    summary_neutral: int


class SentimentOverviewResponse(BaseModel):
    topics: list[SentimentTopicOverview]


class SentimentPoint(BaseModel):
    date: str
    bullish: int
    bearish: int
    neutral: int
    total: int
    score: float


class SentimentSummaryPoint(BaseModel):
    name: str
    date: date | None
    institution: str | None = None
    title: str
    sentiment: str | None = None


class SentimentSeriesResponse(BaseModel):
    topic: str
    bucket: str
    points: list[SentimentPoint]
    summaries: list[SentimentSummaryPoint]


class FuturesTurnoverPoint(BaseModel):
    trade_date: date
    turnover: float
    unit: str


class FuturesTurnoverListResponse(BaseModel):
    items: list[FuturesTurnoverPoint]
    total: int
    limit: int | None = None
    offset: int = 0


class FuturesTurnoverDetailResponse(BaseModel):
    trade_date: date
    turnover: float
    unit: str


class IndicatorMeta(BaseModel):
    indicator_id: int
    sheet_code: str
    seq_name: str
    display_name: str
    indicator_name: str | None = None
    unit: str | None = None
    country: str | None = None
    frequency: str | None = None
    source_name: str | None = None
    semantic_status: str
    start_date: str | None = None
    end_date: str | None = None
    row_count: int | None = None


class IndicatorListResponse(BaseModel):
    items: list[IndicatorMeta]
    total: int
    limit: int | None = None
    offset: int = 0


class IndicatorSeriesPoint(BaseModel):
    trade_date: date
    value: float


class IndicatorSeriesResponse(BaseModel):
    indicator_id: int
    items: list[IndicatorSeriesPoint]
    total: int
    limit: int | None = None
    offset: int = 0


class CalendarEventItem(BaseModel):
    event_id: str
    occur_date: str
    occur_time: str
    occur_datetime: str
    indicator_name: str
    home_country: int
    indicator_former: float | None = None
    indicator_forecast: float | None = None
    indicator_fact: float | None = None
    former_raw: str | None = None
    forecast_raw: str | None = None
    fact_raw: str | None = None


class CalendarEventsResponse(BaseModel):
    items: list[CalendarEventItem]
    total: int
    limit: int
    offset: int


class TwitterPost(BaseModel):
    tweet_id: str
    twitter_user_id: str | None = None
    user_name: str | None = None
    author_display_name: str | None = None
    url: str | None = None
    text: str
    tweet_type: str | None = None
    lang: str | None = None
    source: str | None = None
    is_reply: int | None = None
    is_retweet: int | None = None
    is_quote: int | None = None
    quoted_tweet_id: str | None = None
    created_at_twitter: str | None = None
    like_count: int | None = None
    reply_count: int | None = None
    retweet_count: int | None = None
    quote_count: int | None = None
    view_count: int | None = None
    bookmark_count: int | None = None


class TwitterPostsResponse(BaseModel):
    items: list[TwitterPost]
    total: int
    limit: int
    offset: int


class WechatArticle(BaseModel):
    url: str
    publish_date: str
    title: str
    related_party: str
    created_at: str | None = None


class WechatArticlesResponse(BaseModel):
    items: list[WechatArticle]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# 通用错误 / 认证 / 系统状态
# ---------------------------------------------------------------------------
class ErrorResponse(BaseModel):
    """统一错误响应体，所有 4xx / 5xx 均使用该结构。"""

    code: str = Field(description="稳定的机器可读错误码，例如 MARKET_ASSET_NOT_FOUND")
    message: str = Field(description="面向用户的中文错误描述")
    field_errors: dict[str, str] = Field(default_factory=dict, description="参数级错误：字段名 -> 原因")


class TokenRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64, description="登录用户名")
    password: str = Field(min_length=1, max_length=256, description="登录密码")


class TokenResponse(BaseModel):
    access_token: str = Field(description="JWT 访问令牌")
    token_type: str = Field(default="bearer", description="固定为 bearer")
    expires_in: int = Field(description="有效期（秒）")
    roles: list[str] = Field(default_factory=list, description="该账号拥有的角色")


class UserInfo(BaseModel):
    username: str
    roles: list[str]
    auth_enabled: bool = Field(description="服务端是否启用认证；关闭时所有请求按 admin 处理")


class HealthResponse(BaseModel):
    status: str = Field(description="固定为 ok")
    version: str
    uptime_seconds: float


class DatasetStatus(BaseModel):
    name: str
    path: str
    exists: bool
    size_bytes: int


class RateLimitStatus(BaseModel):
    enabled: bool
    per_minute: int
    burst: int


class SystemStatusResponse(BaseModel):
    version: str
    auth_enabled: bool
    rate_limit: RateLimitStatus
    datasets: list[DatasetStatus]
    websocket_clients: int


# ---------------------------------------------------------------------------
# 市场状态与风险预警流水线
# ---------------------------------------------------------------------------
class PipelineTaskRequest(BaseModel):
    """提交一条流水线任务（当前仅支持按交易日回放）。"""

    task_type: Literal["replay"] = Field(default="replay", description="任务类型，当前仅支持 replay")
    assets: list[str] | None = Field(
        default=None, max_length=20, description="参与计算与预警的资产，默认取配置中的核心资产"
    )
    core_assets: list[str] | None = Field(
        default=None, max_length=20, description="参与市场状态投票的核心资产，默认同上"
    )
    bars: int = Field(default=120, ge=5, le=1000, description="回放最近多少个交易日")


class PipelineTaskInfo(BaseModel):
    id: int
    task_type: str
    status: str = Field(description="pending / running / succeeded / failed")
    params: dict[str, Any]
    result: dict[str, Any] | None = None
    error: str | None = None
    attempts: int
    max_attempts: int
    worker: str | None = None
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None


class PipelineTaskListResponse(BaseModel):
    items: list[PipelineTaskInfo]


class PipelineStateItem(BaseModel):
    trade_date: str
    label: str = Field(description="bull/mixed/... 与 low/mid/high 波动组合的状态标签")
    trend: str
    vol_bucket: str
    confidence: float = Field(description="核心资产中同一状态标签的占比（0-1）")
    breadth_20: float | None = Field(default=None, description="20 日上涨资产占比（0-1）")
    details: dict[str, Any] = Field(default_factory=dict, description="各资产特征、投票明细")
    computed_at: str
    task_id: int | None = None


class PipelineStateListResponse(BaseModel):
    items: list[PipelineStateItem]


class PipelineAlertItem(BaseModel):
    id: int
    trade_date: str
    rule: str = Field(description="PRICE_MOVE / VOL_SPIKE / DRAWDOWN / STATE_SHIFT")
    level: str = Field(description="warning / high")
    scope: str = Field(description="资产名，市场级规则为 MARKET")
    value: float | None = None
    threshold: float | None = None
    message: str
    created_at: str
    task_id: int | None = None


class PipelineAlertAssetStat(BaseModel):
    asset: str = Field(description="资产名（scope），已排除市场级的 MARKET")
    count: int
    high: int = Field(description="其中高风险条数")
    latest_date: str | None = None


class PipelineAlertSummary(BaseModel):
    """当前筛选条件下的服务端聚合，与列表使用同一 WHERE 条件。"""

    high: int
    warning: int
    assets: int = Field(description="受影响资产数（不含 MARKET）")
    days: int = Field(description="涉及的有数据交易日数")
    by_rule: dict[str, int] = Field(default_factory=dict)
    top_assets: list[PipelineAlertAssetStat] = Field(default_factory=list)
    peak_date: str | None = Field(default=None, description="事件最多的交易日")
    peak_count: int = 0
    previous_total: int | None = Field(
        default=None, description="前一等长区间的同条件事件数；基准超出库内最早日期时为 null"
    )


class PipelineAlertRange(BaseModel):
    """库内真实可查询范围，前端不得选到范围外日期。"""

    min_date: str | None = None
    max_date: str | None = None
    latest_date: str | None = None
    assets: list[str] = Field(default_factory=list)
    trading_dates: list[str] = Field(default_factory=list, description="最近有数据的交易日（倒序）")


class PipelineAlertListResponse(BaseModel):
    items: list[PipelineAlertItem]
    total: int = Field(description="全库事件总数（不受筛选影响）")
    filtered_total: int = Field(description="当前筛选条件的事件数")
    offset: int = 0
    range: PipelineAlertRange
    summary: PipelineAlertSummary


class PipelineDemoSeedResponse(BaseModel):
    assets: list[str]
    rows: int
    start_date: str
    end_date: str
    seed: int | None = None


class PipelineDemoPurgeResponse(BaseModel):
    assets: int
    rows: int


# ---------------------------------------------------------------------------
# 宏观事件人工标注
# ---------------------------------------------------------------------------
class AnnotationAssetDirection(BaseModel):
    direction: str | None = None
    score: int | None = None


class AnnotationLabel(BaseModel):
    event_type: str | None = None
    sentiment: str | None = None
    macro_meaning: list[str] = Field(default_factory=list)
    asset_directions: dict[str, AnnotationAssetDirection] = Field(default_factory=dict)
    confidence: str | None = None
    rationale: str | None = None
    horizon: str | None = None
    importance: str | None = None
    period: str | None = None
    release_at: str | None = None
    event_at: str | None = None
    ingested_at: str | None = None
    event_group: str | None = None


class AnnotationItem(AnnotationLabel):
    event_id: str
    version: int
    status: str
    spec_version: str
    annotator: str | None = None
    reviewer: str | None = None
    annotated_at: str | None = None
    reviewed_at: str | None = None
    assignee: str | None = None
    claimed_at: str | None = None
    updated_at: str


class AnnotationPeer(BaseModel):
    event_id: str
    annotator: str
    version: int
    event_type: str | None = None
    sentiment: str | None = None
    macro_meaning: list[str] = Field(default_factory=list)
    asset_directions: dict[str, AnnotationAssetDirection] = Field(default_factory=dict)
    confidence: str | None = None
    rationale: str | None = None
    horizon: str | None = None
    importance: str | None = None
    created_at: str
    updated_at: str


class AnnotationSaveRequest(BaseModel):
    label: AnnotationLabel
    action: str = Field(description="save|submit|revise|confirm|reject|arbitrate")
    expected_version: int | None = None
    note: str | None = None


class AnnotationPeerRequest(BaseModel):
    label: AnnotationLabel
    expected_version: int | None = None


class AnnotationEventListItem(BaseModel):
    event_id: str
    occur_date: str
    occur_time: str
    occur_datetime: str
    indicator_name: str
    home_country: int
    indicator_former: float | None = None
    indicator_forecast: float | None = None
    indicator_fact: float | None = None
    annotation_status: str
    event_type: str | None = None
    source_type: str = "calendar"
    source: str | None = None
    category: str | None = None
    category_label: str | None = None
    importance: str | None = None
    horizon: str | None = None
    assignee: str | None = None
    reviewer: str | None = None
    version: int | None = None
    has_label: bool = False
    period: str | None = None


class AnnotationEventListResponse(BaseModel):
    items: list[AnnotationEventListItem]
    total: int
    limit: int
    offset: int


class AnnotationPrediction(BaseModel):
    event_id: str
    model_version: str
    source: str
    event_type: str | None = None
    macro_meaning: list[str] = Field(default_factory=list)
    asset_directions: dict[str, AnnotationAssetDirection] = Field(default_factory=dict)
    confidence: str | None = None
    rationale: str | None = None
    evidence: dict | None = None
    created_at: str


class AnnotationHistoryItem(BaseModel):
    id: int
    event_id: str
    version: int
    status: str
    snapshot: dict
    action: str
    actor: str | None = None
    note: str | None = None
    created_at: str


class AnnotationDetailResponse(BaseModel):
    event: dict | None = None
    annotation: AnnotationItem | None = None
    peers: list[AnnotationPeer] = Field(default_factory=list)
    predictions: list[AnnotationPrediction] = Field(default_factory=list)
    history: list[AnnotationHistoryItem] = Field(default_factory=list)
    agreement: dict | None = None
    allowed_actions: list[str] = Field(default_factory=list)
    next_statuses: list[str] = Field(default_factory=list)


class AnnotationStatsResponse(BaseModel):
    total: int
    by_status: dict[str, int] = Field(default_factory=dict)
    by_event_type: dict[str, int] = Field(default_factory=dict)
    by_sentiment: dict[str, int] = Field(default_factory=dict)
    by_horizon: dict[str, int] = Field(default_factory=dict)
    by_importance: dict[str, int] = Field(default_factory=dict)
    by_macro_meaning: dict[str, int] = Field(default_factory=dict)
    by_direction: dict[str, dict[str, int]] = Field(default_factory=dict)
    by_annotator: dict[str, int] = Field(default_factory=dict)
    pending_count: int = 0
    submitted_count: int = 0
    confirmed_count: int
    rejected_count: int = 0
    disagreement_count: int = 0
    peer_annotation_count: int = 0
    total_calendar_events: int | None = None
    trainable: int


class AnnotationModelRun(BaseModel):
    model_version: str
    spec_version: str
    feature_version: str
    train_start: str | None = None
    train_end: str | None = None
    test_start: str | None = None
    test_end: str | None = None
    sample_count: int
    train_count: int
    test_count: int
    excluded_count: int = 0
    metrics: dict | None = None
    per_class: dict | None = None
    targets: dict | None = None
    warnings: list[str] = Field(default_factory=list)
    is_active: bool
    created_at: str


class AnnotationSpecResponse(BaseModel):
    spec_version: str
    event_types: list[dict]
    sentiments: list[dict]
    macro_meanings: list[dict]
    asset_classes: list[dict]
    directions: list[dict]
    confidences: list[dict]
    statuses: list[dict]
    horizons: list[dict]
    importances: list[dict]
    score_min: int
    score_max: int
    score_meaning: dict
    horizon_definition: dict
    importance_definition: dict
    trainable_statuses: list[str]
    annotator_roles: list[str]
    reviewer_roles: list[str]
    review_actions: list[str]
    annotate_actions: list[str]
    model_targets: list[dict]
    confidence_source: str

