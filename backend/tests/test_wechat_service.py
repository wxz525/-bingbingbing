"""WechatService 的单元测试（使用临时 SQLite，不接触正式 wechat.db）。"""
from __future__ import annotations

import pytest

from app.wechat_repository import WechatRepository
from app.wechat_service import WechatService


def _row(url, date="2024-01-01", title="测试文章", related_party="测试主体"):
    return {
        "链接": url,
        "日期": date,
        "文章标题": title,
        "相关方": related_party,
    }


def _seed_rows():
    return [
        _row("https://example.com/a", "2024-01-01", "文章A", "主体甲"),
        _row("https://example.com/b", "2024-01-02", "文章B", "主体乙"),
        _row("https://example.com/c", "2024-01-03", "文章C标题", "主体甲"),
    ]


@pytest.fixture
def service(tmp_path):
    repository = WechatRepository(tmp_path / "wechat.db")
    repository.init_schema()
    repository.import_rows(_seed_rows())
    return WechatService(repository)


def test_query_all(service):
    response = service.query_articles(limit=100)
    assert response.total == 3
    assert len(response.items) == 3


def test_query_pagination(service):
    response = service.query_articles(limit=2, offset=1)
    assert response.total == 3
    assert len(response.items) == 2
    assert response.limit == 2
    assert response.offset == 1


def test_query_date_range(service):
    response = service.query_articles(start="2024-01-02", end="2024-01-03", limit=100)
    assert response.total == 2


def test_query_title_keyword(service):
    response = service.query_articles(title="标题", limit=100)
    assert response.total == 1
    assert response.items[0].title == "文章C标题"


def test_query_related_party(service):
    response = service.query_articles(related_party="主体甲", limit=100)
    assert response.total == 2
    assert all(a.related_party == "主体甲" for a in response.items)


def test_query_empty(service):
    response = service.query_articles(title="不存在", limit=100)
    assert response.total == 0
    assert response.items == []


def test_url_and_fields_preserved(service):
    response = service.query_articles(related_party="主体乙", limit=100)
    assert response.total == 1
    item = response.items[0]
    assert item.url == "https://example.com/b"
    assert item.title == "文章B"
    assert item.publish_date == "2024-01-02"
    assert item.related_party == "主体乙"
