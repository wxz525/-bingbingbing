"""MarketDataRepository（SQLite 版）测试。"""

from __future__ import annotations

from pathlib import Path

from app.market_repository import MarketDataRepository
from app.scripts.import_market import import_market
from test_market_import import read_csv_points, write_market_fixture


def _build(tmp_path: Path) -> MarketDataRepository:
    data_dir = tmp_path / "data"
    write_market_fixture(data_dir)
    db = tmp_path / "market.db"
    import_market(db, data_dir)
    return MarketDataRepository(db)


def test_list_assets(tmp_path: Path) -> None:
    repo = _build(tmp_path)
    assets = repo.list_assets()
    names = [str(item["name"]) for item in assets]
    assert len(assets) == 3
    assert "沪深300" in names
    assert "美国10年国债收益率" in names
    assert "COMEX黄金期货" in names
    assert "全球高收益债" not in names  # status=缺失 不返回


def test_list_assets_fields(tmp_path: Path) -> None:
    repo = _build(tmp_path)
    asset = next(item for item in repo.list_assets() if item["name"] == "沪深300")
    assert asset["category"] == "中国权益"
    assert asset["wind_code"] == "000300.SH"
    assert asset["field"] == "close"
    assert asset["start_date"] == "2024-01-02"
    assert asset["end_date"] == "2024-01-04"
    assert asset["row_count"] == 3


def test_get_series(tmp_path: Path) -> None:
    repo = _build(tmp_path)
    points = repo.get_series("沪深300")
    assert points == [("2024-01-02", 3500.5), ("2024-01-03", 3520.0), ("2024-01-04", 3480.2)]


def test_get_series_not_found(tmp_path: Path) -> None:
    repo = _build(tmp_path)
    assert repo.get_series("不存在的资产") is None
    assert repo.get_series("全球高收益债") is None


def test_count(tmp_path: Path) -> None:
    repo = _build(tmp_path)
    assert repo.count() == 9


def test_check_integrity(tmp_path: Path) -> None:
    repo = _build(tmp_path)
    integrity = repo.check_integrity()
    assert integrity["asset_count"] == 3
    assert integrity["total_rows"] == 9
    assert integrity["dup_series"] == 0
    assert integrity["null_value"] == 0
    assert integrity["orphan_series"] == 0


def test_csv_sqlite_consistency(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    write_market_fixture(data_dir)
    db = tmp_path / "market.db"
    import_market(db, data_dir)
    repo = MarketDataRepository(db)

    for name in ["沪深300", "美国10年国债收益率", "COMEX黄金期货"]:
        csv_points = read_csv_points(data_dir / f"{name}.csv")
        db_points = repo.get_series(name)
        assert db_points == csv_points


def test_empty_db(tmp_path: Path) -> None:
    db = tmp_path / "market.db"
    repo = MarketDataRepository(db)
    assert repo.list_assets() == []
    assert repo.get_series("沪深300") is None
    assert repo.count() == 0
    integrity = repo.check_integrity()
    assert integrity["total_rows"] == 0
