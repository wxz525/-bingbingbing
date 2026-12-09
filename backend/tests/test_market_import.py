"""市场行情数据导入测试。"""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from app.market_repository import MarketDataRepository
from app.scripts.import_market import import_market

MAPPING_FIELDS = ["大类", "名称", "Wind代码", "字段", "交易日历", "起始", "结束", "条数", "状态", "备注"]


def write_market_fixture(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    mapping_rows = [
        {"大类": "中国权益", "名称": "沪深300", "Wind代码": "000300.SH", "字段": "close", "交易日历": "上交所交易日", "起始": "2024-01-02", "结束": "2024-01-04", "条数": "3", "状态": "ok", "备注": "指数"},
        {"大类": "全球债券", "名称": "美国10年国债收益率", "Wind代码": "G0000891", "字段": "yield", "交易日历": "公布日", "起始": "2024-01-02", "结束": "2024-01-04", "条数": "3", "状态": "ok", "备注": "收益率"},
        {"大类": "大宗商品", "名称": "COMEX黄金期货", "Wind代码": "GC.CMX", "字段": "close", "交易日历": "COMEX", "起始": "2024-01-02", "结束": "2024-01-04", "条数": "3", "状态": "ok", "备注": ""},
        {"大类": "全球债券", "名称": "全球高收益债", "Wind代码": "", "字段": "", "交易日历": "", "起始": "", "结束": "", "条数": "0", "状态": "缺失", "备注": "缺失"},
    ]
    with (data_dir / "代码对照.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=MAPPING_FIELDS)
        writer.writeheader()
        writer.writerows(mapping_rows)

    series = {
        "沪深300": ("close", [("2024-01-02", "3500.5"), ("2024-01-03", "3520.0"), ("2024-01-04", "3480.2")]),
        "美国10年国债收益率": ("yield", [("2024-01-02", "4.05"), ("2024-01-03", "4.10"), ("2024-01-04", "4.08")]),
        "COMEX黄金期货": ("close", [("2024-01-02", "2050.0"), ("2024-01-03", "2060.0"), ("2024-01-04", "2055.0")]),
    }
    for name, (field, points) in series.items():
        with (data_dir / f"{name}.csv").open("w", encoding="utf-8-sig", newline="") as handle:
            handle.write(f"date,{field}\n")
            for date_text, value in points:
                handle.write(f"{date_text},{value}\n")


def read_csv_points(path: Path) -> list[tuple[str, float]]:
    points: list[tuple[str, float]] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        next(reader, None)
        for row in reader:
            if len(row) >= 2 and row[0].strip() and row[1].strip():
                points.append((row[0].strip(), float(row[1].strip())))
    return points


def test_import_normal(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    write_market_fixture(data_dir)
    db = tmp_path / "market.db"

    result = import_market(db, data_dir)

    assert result["ok_asset_count"] == 3
    assert result["mapping_count"] == 4
    assert result["total_imported"] == 9
    assert result["total_skipped"] == 0


def test_import_field_type(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    write_market_fixture(data_dir)
    db = tmp_path / "market.db"
    import_market(db, data_dir)

    repo = MarketDataRepository(db)
    assets = {str(item["name"]): item for item in repo.list_assets()}
    assert assets["沪深300"]["field"] == "close"
    assert assets["美国10年国债收益率"]["field"] == "yield"


def test_import_missing_asset_has_no_series(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    write_market_fixture(data_dir)
    db = tmp_path / "market.db"
    import_market(db, data_dir)

    repo = MarketDataRepository(db)
    # status=缺失 的资产不在 list_assets，且 get_series 返回 None
    assert repo.get_series("全球高收益债") is None


def test_import_idempotent(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    write_market_fixture(data_dir)
    db = tmp_path / "market.db"

    import_market(db, data_dir)
    first_count = MarketDataRepository(db).count()
    import_market(db, data_dir)
    second_count = MarketDataRepository(db).count()

    assert first_count == 9
    assert second_count == 9
    integrity = MarketDataRepository(db).check_integrity()
    assert integrity["dup_series"] == 0


def test_import_invalid_data_skipped(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    write_market_fixture(data_dir)
    # 追加非法行：空值、非法数值、非法日期
    with (data_dir / "沪深300.csv").open("a", encoding="utf-8-sig", newline="") as handle:
        handle.write("2024-01-05,\n")
        handle.write("2024-01-06,abc\n")
        handle.write("bad-date,3500.0\n")

    db = tmp_path / "market.db"
    result = import_market(db, data_dir)

    assert result["total_skipped"] == 3
    # 沪深300 原始 6 行，有效 3 行
    asset_stat = next(item for item in result["files"] if item["name"] == "沪深300")
    assert asset_stat["raw"] == 6
    assert asset_stat["imported"] == 3
    assert asset_stat["skipped"] == 3


def test_import_rollback_on_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "data"
    write_market_fixture(data_dir)
    db = tmp_path / "market.db"

    def boom(path: Path) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr("app.scripts.import_market.parse_points", boom)

    with pytest.raises(RuntimeError):
        import_market(db, data_dir)

    repo = MarketDataRepository(db)
    assert repo.count() == 0
    assert repo.list_assets() == []


def test_import_mapping_not_found(tmp_path: Path) -> None:
    db = tmp_path / "market.db"
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    with pytest.raises(FileNotFoundError):
        import_market(db, empty_dir)
