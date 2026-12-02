"""微信公众号文章业务 Service。

将 WechatRepository 的查询结果组装为 API 响应模型，忠实保留原始字段：
URL 主键、文章标题、相关方、发布日期原样透传，不修改原始链接、
不做文章内容推断或情绪分析。
"""
from __future__ import annotations

from app.schemas import WechatArticle, WechatArticlesResponse
from app.wechat_repository import WechatRepository


class WechatService:
    """微信公众号文章的查询业务逻辑。"""

    def __init__(self, repository: WechatRepository) -> None:
        self._repository = repository

    def query_articles(
        self,
        start: str | None = None,
        end: str | None = None,
        related_party: str | None = None,
        title: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> WechatArticlesResponse:
        """按日期 / 相关方 / 标题分页查询公众号文章。"""
        rows = self._repository.query_articles(
            start, end, related_party, title, limit, offset
        )
        total = self._repository.count_articles(start, end, related_party, title)
        items = [WechatArticle(**row) for row in rows]
        return WechatArticlesResponse(
            items=items,
            total=total,
            limit=limit,
            offset=offset,
        )
