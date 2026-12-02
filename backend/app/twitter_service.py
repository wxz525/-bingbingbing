"""Twitter 科技舆情业务 Service。

将 TwitterRepository 的查询结果组装为 API 响应模型，忠实保留原始字段：
tweet_id 保持字符串（避免精度丢失），text 原始内容与时间字段原样透传，
不做情绪分析或语义推断。
"""
from __future__ import annotations

from app.schemas import TwitterPost, TwitterPostsResponse
from app.twitter_repository import TwitterRepository


class TwitterService:
    """Twitter 推文的查询业务逻辑。"""

    def __init__(self, repository: TwitterRepository) -> None:
        self._repository = repository

    def query_posts(
        self,
        start: str | None = None,
        end: str | None = None,
        keyword: str | None = None,
        tweet_type: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> TwitterPostsResponse:
        """按时间 / 关键词 / 类型分页查询推文。"""
        rows = self._repository.query_posts(
            start, end, keyword, tweet_type, limit, offset
        )
        total = self._repository.count_posts(start, end, keyword, tweet_type)
        items = [TwitterPost(**row) for row in rows]
        return TwitterPostsResponse(
            items=items,
            total=total,
            limit=limit,
            offset=offset,
        )
