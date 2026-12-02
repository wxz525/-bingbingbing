"""Settings 中五个 SQLite 数据库路径配置的单元测试。"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.config import Settings

# 测试中需要隔离的相关环境变量，避免外部 .env / 环境污染影响断言。
_DB_ENV_KEYS = (
    "INDICATOR_DB_PATH",
    "CALENDAR_DB_PATH",
    "TWITTER_DB_PATH",
    "WECHAT_DB_PATH",
    "FUTURES_DB_PATH",
    "DATA_DIR",
    "NEWS_INDEX_DIR",
)


@pytest.fixture
def make_settings(monkeypatch):
    """构造一个隔离了 .env 文件与相关环境变量的 Settings 实例。"""

    def _make(**env: str) -> Settings:
        for key in _DB_ENV_KEYS:
            monkeypatch.delenv(key, raising=False)
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        return Settings(
            _env_file=None,
            mysql_user="test_user",
            mysql_password="test_password",
        )

    return _make


def test_default_db_paths(make_settings, tmp_path):
    data_dir = tmp_path / "data"
    settings = make_settings(DATA_DIR=str(data_dir))
    assert settings.indicator_db_path == data_dir / ".indicator-index" / "indicator.db"
    assert settings.calendar_db_path == data_dir / ".calendar-index" / "calendar.db"
    assert settings.twitter_db_path == data_dir / ".twitter-index" / "twitter.db"
    assert settings.wechat_db_path == data_dir / ".wechat-index" / "wechat.db"
    assert settings.futures_db_path == data_dir / ".futures-index" / "futures.db"


def test_env_override_each(make_settings, tmp_path):
    overrides = {
        "INDICATOR_DB_PATH": str(tmp_path / "i.db"),
        "CALENDAR_DB_PATH": str(tmp_path / "c.db"),
        "TWITTER_DB_PATH": str(tmp_path / "t.db"),
        "WECHAT_DB_PATH": str(tmp_path / "w.db"),
        "FUTURES_DB_PATH": str(tmp_path / "f.db"),
    }
    settings = make_settings(DATA_DIR=str(tmp_path / "data"), **overrides)
    assert settings.indicator_db_path == tmp_path / "i.db"
    assert settings.calendar_db_path == tmp_path / "c.db"
    assert settings.twitter_db_path == tmp_path / "t.db"
    assert settings.wechat_db_path == tmp_path / "w.db"
    assert settings.futures_db_path == tmp_path / "f.db"


def test_absolute_path_used_directly(make_settings, tmp_path):
    absolute = tmp_path / "abs" / "indicator.db"
    settings = make_settings(
        DATA_DIR=str(tmp_path / "data"),
        INDICATOR_DB_PATH=str(absolute),
    )
    assert settings.indicator_db_path == absolute


def test_relative_path_resolved_against_data_root(make_settings, tmp_path):
    data_dir = tmp_path / "data"
    settings = make_settings(
        DATA_DIR=str(data_dir),
        INDICATOR_DB_PATH="custom/indicator.db",
    )
    # 相对路径相对于 data 根目录解析
    assert settings.indicator_db_path == data_dir / "custom" / "indicator.db"


def test_data_dir_changes_default(make_settings, tmp_path):
    first = tmp_path / "d1"
    second = tmp_path / "d2"
    s1 = make_settings(DATA_DIR=str(first))
    s2 = make_settings(DATA_DIR=str(second))
    assert s1.indicator_db_path == first / ".indicator-index" / "indicator.db"
    assert s2.indicator_db_path == second / ".indicator-index" / "indicator.db"
    assert s1.calendar_db_path == first / ".calendar-index" / "calendar.db"
    assert s2.futures_db_path == second / ".futures-index" / "futures.db"


def test_news_index_path_unchanged(make_settings, tmp_path):
    # 未设置 NEWS_INDEX_DIR 时，仍走原有的 home 缓存默认路径
    settings = make_settings(DATA_DIR=str(tmp_path / "data"))
    assert settings.news_index_path == Path.home() / ".cache" / "fund-archive" / "news.db"

    # 设置 NEWS_INDEX_DIR 时，仍为 NEWS_INDEX_DIR / news.db
    news_dir = tmp_path / "news-index"
    settings2 = make_settings(
        DATA_DIR=str(tmp_path / "data"),
        NEWS_INDEX_DIR=str(news_dir),
    )
    assert settings2.news_index_path == news_dir / "news.db"


def test_no_file_creation(make_settings, tmp_path):
    data_dir = tmp_path / "data"
    settings = make_settings(DATA_DIR=str(data_dir))
    paths = (
        settings.indicator_db_path,
        settings.calendar_db_path,
        settings.twitter_db_path,
        settings.wechat_db_path,
        settings.futures_db_path,
    )
    for path in paths:
        assert not path.exists()
    # data 根目录本身也不应被创建
    assert not data_dir.exists()
