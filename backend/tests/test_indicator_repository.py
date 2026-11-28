"""IndicatorRepository 的单元测试（全部使用临时 SQLite，不接触 news.db）。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.indicator_repository import IndicatorRepository

DATA_DIR = Path(__file__).resolve().parents[2] / "data"


def _metadata():
    return [
        ("X01", "序列1", "X01-序列1", None, None, None, None, None, "unknown", "2023-01-01", "2023-01-03", 3),
        ("X01", "序列2", "X01-序列2", None, None, None, None, None, "unknown", "2023-01-01", "2023-01-03", 2),
    ]


def _observations():
    return [
        ("X01", "序列1", "2023-01-01", 1.0),
        ("X01", "序列1", "2023-01-02", 2.0),
        ("X01", "序列1", "2023-01-03", 3.0),
        ("X01", "序列2", "2023-01-01", 10.0),
        ("X01", "序列2", "2023-01-03", 30.0),
    ]


@pytest.fixture
def repo(tmp_path):
    repository = IndicatorRepository(tmp_path / "test.db")
    repository.init_schema()
    return repository


def _count(repo, sql):
    with repo._connect() as conn:
        return conn.execute(sql).fetchone()[0]


def test_init_schema(repo):
    with repo._connect() as conn:
        tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"dim_indicator", "indicator"} <= tables


def test_import_data_normal(repo):
    stats = repo.import_data(_metadata(), _observations())
    assert stats["metadata_count"] == 2
    assert stats["inserted"] == 5
    assert stats["skipped"] == 0
    assert _count(repo, "SELECT COUNT(*) FROM dim_indicator") == 2
    assert _count(repo, "SELECT COUNT(*) FROM indicator") == 5


def test_duplicate_import_no_double(repo):
    repo.import_data(_metadata(), _observations())
    stats = repo.import_data(_metadata(), _observations())
    assert stats["inserted"] == 0
    assert stats["skipped"] == 5
    assert _count(repo, "SELECT COUNT(*) FROM dim_indicator") == 2
    assert _count(repo, "SELECT COUNT(*) FROM indicator") == 5


def test_get_series_range(repo):
    repo.import_data(_metadata(), _observations())
    target = next(
        i for i in repo.list_indicators() if i["sheet_code"] == "X01" and i["seq_name"] == "序列1"
    )
    series = repo.get_series(target["indicator_id"], "2023-01-02", "2023-01-03")
    assert [r["trade_date"] for r in series] == ["2023-01-02", "2023-01-03"]
    assert [r["value"] for r in series] == [2.0, 3.0]


def test_get_series_nonexistent_id(repo):
    assert repo.get_series(9999) == []


def test_transaction_rollback(repo):
    # 观测引用了未定义的 (sheet_code, seq_name)，整体应回滚，元数据不残留
    with pytest.raises(ValueError):
        repo.import_data(_metadata(), [("X99", "序列1", "2023-01-01", 1.0)])
    assert _count(repo, "SELECT COUNT(*) FROM dim_indicator") == 0
    assert _count(repo, "SELECT COUNT(*) FROM indicator") == 0


def test_foreign_key_enforced(repo):
    repo.import_data(_metadata(), [])
    with pytest.raises(sqlite3.IntegrityError):
        with repo._connect() as conn:
            conn.execute(
                "INSERT INTO indicator (indicator_id, trade_date, value) VALUES (999, '2023-01-01', 1.0)"
            )


def test_import_from_excel_real(tmp_path):
    repository = IndicatorRepository(tmp_path / "real.db")
    repository.init_schema()
    stats = repository.import_from_excel(DATA_DIR / "指标集1_数据.xlsx")

    assert stats["indicator_count"] == 81
    assert stats["observation_records"] == 281_166
    assert stats["null_skipped"] == 11_783

    integrity = repository.check_integrity()
    assert integrity["dim_indicator_rows"] == 81
    assert integrity["indicator_rows"] == 281_166
    assert integrity["orphan_indicator_ids"] == 0
    assert integrity["duplicate_keys"] == 0
    assert integrity["null_trade_date"] == 0
    assert integrity["null_value"] == 0

    # 重复导入不翻倍
    stats2 = repository.import_from_excel(DATA_DIR / "指标集1_数据.xlsx")
    assert stats2["inserted"] == 0
    assert stats2["skipped_existing"] == 281_166
    assert repository.check_integrity()["indicator_rows"] == 281_166


# ------------------------------------------------------------------ #
# count 接口
# ------------------------------------------------------------------ #
def test_count_empty(repo):
    assert repo.count() == 0


def test_count_after_import(repo):
    repo.import_data(_metadata(), _observations())
    assert repo.count() == 5


def test_count_matches_observations(repo):
    repo.import_data(_metadata(), _observations())
    with repo._connect() as conn:
        actual = conn.execute("SELECT COUNT(*) FROM indicator").fetchone()[0]
    assert repo.count() == actual == 5
