"""FuturesTurnoverRepository 的单元测试（全部使用临时 SQLite 与临时 Excel，不接触 news.db）。"""
from __future__ import annotations

import math
import sqlite3
from datetime import datetime
from pathlib import Path

import openpyxl
import pytest

from app.futures_turnover_repository import FuturesTurnoverRepository


def _row(
    date: str | datetime = "2024/1/2",
    turnover: float = 1.2345,
    **overrides,
) -> dict:
    row = {"日期": date, "成交额（万亿元）": turnover}
    row.update(overrides)
    return row


@pytest.fixture
def repo(tmp_path):
    repository = FuturesTurnoverRepository(tmp_path / "futures.db")
    repository.init_schema()
    return repository


def _make_xlsx(
    path: Path,
    rows: list[list],
    sheet_name: str = "Sheet1",
    header: tuple = ("日期", "成交额（万亿元）"),
) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name
    ws.append(list(header))
    for r in rows:
        ws.append(r)
    wb.save(path)
    wb.close()


# ------------------------------------------------------------------ #
# 1. 表结构正确
# ------------------------------------------------------------------ #
def test_table_and_columns(repo):
    with repo._connect() as conn:
        cols = {r["name"]: r for r in conn.execute("PRAGMA table_info(commodity_futures_turnover)")}
    assert set(cols) == {
        "trade_date", "turnover", "unit", "source_file", "imported_at", "updated_at",
    }
    assert cols["trade_date"]["pk"] == 1
    assert cols["turnover"]["notnull"] == 1
    assert cols["unit"]["notnull"] == 1
    assert cols["imported_at"]["notnull"] == 1
    # updated_at 允许 NULL
    assert cols["updated_at"]["notnull"] == 0


# ------------------------------------------------------------------ #
# 不创建 turnover 索引（仅主键自带索引）
# ------------------------------------------------------------------ #
def test_no_turnover_index(repo):
    with repo._connect() as conn:
        idxs = {
            r["name"]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' "
                "AND tbl_name='commodity_futures_turnover'"
            )
        }
    # 主键自带索引名为 sqlite_autoindex_...，不应存在任何业务自建索引
    user_idxs = {name for name in idxs if not name.startswith("sqlite_autoindex")}
    assert user_idxs == set()


# ------------------------------------------------------------------ #
# 2. 主键唯一约束
# ------------------------------------------------------------------ #
def test_trade_date_primary_key_unique(repo):
    with repo._connect() as conn:
        conn.execute(
            "INSERT INTO commodity_futures_turnover (trade_date, turnover, unit) "
            "VALUES ('2024-01-01', 1.0, '万亿元')"
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO commodity_futures_turnover (trade_date, turnover, unit) "
                "VALUES ('2024-01-01', 2.0, '万亿元')"
            )


# ------------------------------------------------------------------ #
# 3. 日期正常解析
# ------------------------------------------------------------------ #
def test_date_parsed_to_iso(repo):
    repo.import_rows([_row(date="2024/1/2", turnover=1.0)])
    assert repo.get_by_date("2024-01-02")["trade_date"] == "2024-01-02"


def test_date_from_datetime_cell(repo):
    repo.import_rows([_row(date=datetime(2024, 3, 4, 0, 0, 0), turnover=2.0)])
    assert repo.get_by_date("2024-03-04") is not None


# ------------------------------------------------------------------ #
# 4. 非法日期跳过
# ------------------------------------------------------------------ #
def test_invalid_date_skipped(repo):
    stats = repo.import_rows([_row(date="不是日期", turnover=1.0)])
    assert stats["skipped"] == 1
    assert stats["field_errors"].get("invalid_date") == 1
    assert repo.count() == 0


# ------------------------------------------------------------------ #
# 5. 成交额正常浮点数入库
# ------------------------------------------------------------------ #
def test_turnover_float_inserted(repo):
    repo.import_rows([_row(date="2024-01-02", turnover=0.846019440655)])
    rec = repo.get_by_date("2024-01-02")
    assert rec["turnover"] == pytest.approx(0.846019440655)


# ------------------------------------------------------------------ #
# 6. 零值允许入库
# ------------------------------------------------------------------ #
def test_zero_turnover_allowed(repo):
    stats = repo.import_rows([_row(date="2024-01-02", turnover=0)])
    assert stats["inserted"] == 1
    assert stats["skipped"] == 0
    rec = repo.get_by_date("2024-01-02")
    assert rec["turnover"] == 0.0


# ------------------------------------------------------------------ #
# 7. 负数拒绝入库
# ------------------------------------------------------------------ #
def test_negative_turnover_rejected(repo):
    stats = repo.import_rows([_row(date="2024-01-02", turnover=-1.5)])
    assert stats["skipped"] == 1
    assert stats["field_errors"].get("turnover_negative") == 1
    assert repo.count() == 0


# ------------------------------------------------------------------ #
# 8. NaN、Inf 拒绝入库
# ------------------------------------------------------------------ #
def test_nan_rejected(repo):
    stats = repo.import_rows([_row(date="2024-01-02", turnover=float("nan"))])
    assert stats["skipped"] == 1
    assert stats["field_errors"].get("turnover_not_finite") == 1
    assert repo.count() == 0


def test_inf_rejected(repo):
    stats = repo.import_rows([_row(date="2024-01-02", turnover=float("inf"))])
    assert stats["skipped"] == 1
    assert stats["field_errors"].get("turnover_not_finite") == 1
    assert repo.count() == 0


def test_neginf_rejected(repo):
    stats = repo.import_rows([_row(date="2024-01-02", turnover=float("-inf"))])
    assert stats["skipped"] == 1
    assert repo.count() == 0


# ------------------------------------------------------------------ #
# 9. 空值和非法文本跳过
# ------------------------------------------------------------------ #
def test_empty_turnover_skipped(repo):
    stats = repo.import_rows([_row(date="2024-01-02", turnover=None)])
    assert stats["skipped"] == 1
    assert stats["field_errors"].get("turnover_empty") == 1
    assert repo.count() == 0


def test_blank_string_turnover_skipped(repo):
    stats = repo.import_rows([_row(date="2024-01-02", turnover="   ")])
    assert stats["skipped"] == 1
    assert stats["field_errors"].get("turnover_empty") == 1
    assert repo.count() == 0


def test_non_numeric_text_skipped(repo):
    stats = repo.import_rows([_row(date="2024-01-02", turnover="成交额")])
    assert stats["skipped"] == 1
    assert stats["field_errors"].get("turnover_non_numeric") == 1
    assert repo.count() == 0


# ------------------------------------------------------------------ #
# 10. 单位正确保存为万亿元
# ------------------------------------------------------------------ #
def test_unit_saved_as_wan_yi(repo):
    repo.import_rows([_row(date="2024-01-02", turnover=1.5)])
    assert repo.get_by_date("2024-01-02")["unit"] == "万亿元"


def test_unit_mismatch_integrity_flag(repo):
    repo.import_rows([_row(date="2024-01-02", turnover=1.5)])
    integrity = repo.check_integrity()
    assert integrity["unit_mismatch"] == 0


# ------------------------------------------------------------------ #
# 11. 首次导入数量正确
# ------------------------------------------------------------------ #
def test_first_import_inserted_count(repo):
    rows = [_row(date=f"2024-01-{i + 1:02d}", turnover=float(i + 1)) for i in range(10)]
    stats = repo.import_rows(rows)
    assert stats["inserted"] == 10
    assert stats["updated"] == 0
    assert stats["skipped"] == 0
    assert repo.count() == 10


# ------------------------------------------------------------------ #
# 12. 二次导入不新增记录
# ------------------------------------------------------------------ #
def test_second_import_no_insert(repo):
    rows = [_row(date=f"2024-01-{i + 1:02d}", turnover=float(i + 1)) for i in range(5)]
    repo.import_rows(rows)
    stats = repo.import_rows(rows)
    assert stats["inserted"] == 0
    assert stats["updated"] == 5
    assert repo.count() == 5


# ------------------------------------------------------------------ #
# 13. 已有日期的成交额更新
# ------------------------------------------------------------------ #
def test_conflict_updates_turnover(repo):
    repo.import_rows([_row(date="2024-01-02", turnover=1.0)])
    stats = repo.import_rows([_row(date="2024-01-02", turnover=9.9)])
    assert stats["inserted"] == 0
    assert stats["updated"] == 1
    assert repo.get_by_date("2024-01-02")["turnover"] == pytest.approx(9.9)
    assert repo.count() == 1


# ------------------------------------------------------------------ #
# 14. imported_at 更新后保持不变
# ------------------------------------------------------------------ #
def test_imported_at_kept_on_update(repo):
    date = "2024-01-02"
    repo.import_rows([_row(date=date, turnover=1.0)])
    with repo._connect() as conn:
        conn.execute(
            "UPDATE commodity_futures_turnover SET imported_at='2020-01-01 00:00:00' "
            "WHERE trade_date=?",
            (date,),
        )
    before = repo.get_by_date(date)["imported_at"]
    assert before == "2020-01-01 00:00:00"

    stats = repo.import_rows([_row(date=date, turnover=2.0)])
    assert stats["updated"] == 1

    after = repo.get_by_date(date)
    assert after["imported_at"] == before  # 首次入库时间不变


# ------------------------------------------------------------------ #
# 15. updated_at 在更新后刷新
# ------------------------------------------------------------------ #
def test_updated_at_refreshed_on_update(repo):
    date = "2024-01-02"
    repo.import_rows([_row(date=date, turnover=1.0)])
    # 首次插入 updated_at 应为 NULL
    assert repo.get_by_date(date)["updated_at"] is None

    # 把 imported_at 固定，便于观察 updated_at 是否独立刷新
    with repo._connect() as conn:
        conn.execute(
            "UPDATE commodity_futures_turnover SET imported_at='2020-01-01 00:00:00', "
            "updated_at=NULL WHERE trade_date=?",
            (date,),
        )

    stats = repo.import_rows([_row(date=date, turnover=2.0)])
    assert stats["updated"] == 1
    rec = repo.get_by_date(date)
    assert rec["updated_at"] is not None
    assert rec["imported_at"] == "2020-01-01 00:00:00"  # 未被覆盖


# ------------------------------------------------------------------ #
# 16. 完整性检查正常工作
# ------------------------------------------------------------------ #
def test_check_integrity_clean(repo):
    rows = [_row(date=f"2024-01-{i + 1:02d}", turnover=float(i + 1)) for i in range(3)]
    repo.import_rows(rows)
    integrity = repo.check_integrity()
    assert integrity["total_rows"] == 3
    assert integrity["duplicate_trade_date"] == 0
    assert integrity["null_trade_date"] == 0
    assert integrity["null_turnover"] == 0
    assert integrity["negative_turnover"] == 0
    assert integrity["unit_mismatch"] == 0
    assert integrity["min_trade_date"] == "2024-01-01"
    assert integrity["max_trade_date"] == "2024-01-03"


# ------------------------------------------------------------------ #
# 17. Excel 表头/工作表错误时拒绝导入
# ------------------------------------------------------------------ #
def test_import_from_excel_wrong_sheet_raises(tmp_path):
    xlsx = tmp_path / "bad_sheet.xlsx"
    _make_xlsx(xlsx, [[datetime(2024, 1, 1), 1.0]], sheet_name="其他")
    repository = FuturesTurnoverRepository(tmp_path / "f.db")
    repository.init_schema()
    with pytest.raises(ValueError, match="未找到预期工作表"):
        repository.import_from_excel(xlsx)


def test_import_from_excel_wrong_header_raises(tmp_path):
    xlsx = tmp_path / "bad_header.xlsx"
    _make_xlsx(
        xlsx,
        [[datetime(2024, 1, 1), 1.0]],
        header=("日期", "成交额"),  # 缺少单位标注
    )
    repository = FuturesTurnoverRepository(tmp_path / "f.db")
    repository.init_schema()
    with pytest.raises(ValueError, match="表头不匹配"):
        repository.import_from_excel(xlsx)


def test_import_from_excel_roundtrip(tmp_path):
    xlsx = tmp_path / "ok.xlsx"
    _make_xlsx(
        xlsx,
        [
            [datetime(2018, 11, 1), 0.846019440655],
            [datetime(2018, 11, 2), 1.01659204334],
        ],
    )
    repository = FuturesTurnoverRepository(tmp_path / "f.db")
    repository.init_schema()
    stats = repository.import_from_excel(xlsx)
    assert stats["inserted"] == 2
    assert stats["skipped"] == 0
    assert repository.count() == 2
    assert repository.get_by_date("2018-11-01")["turnover"] == pytest.approx(0.846019440655)


# ------------------------------------------------------------------ #
# 18. news.db 路径保护
# ------------------------------------------------------------------ #
def test_news_db_guard():
    from app.scripts.import_futures_turnover import _is_news_index_db

    assert _is_news_index_db(Path("data/.news-index/news.db")) is True
    assert _is_news_index_db(Path("data/.news-index/other.db")) is False
    assert _is_news_index_db(Path("data/other/news.db")) is False
    assert _is_news_index_db(Path("tmp/futures.db")) is False


# ------------------------------------------------------------------ #
# 19. 数据库事务异常回滚
# ------------------------------------------------------------------ #
def test_transaction_rollback_on_db_error(repo, monkeypatch):
    """数据库级错误（NOT NULL 违反）发生在第二批时，整个事务应回滚。"""
    import app.futures_turnover_repository as ftr

    monkeypatch.setattr(ftr, "_BATCH_SIZE", 2)
    rows = [_row(date=f"2024-01-{i + 1:02d}", turnover=1.0 + i) for i in range(5)]

    real_clean = FuturesTurnoverRepository._clean_row
    seen = {"n": 0}

    def patched_clean(self, row):
        record, stats = real_clean(row)
        if record is not None:
            seen["n"] += 1
            if seen["n"] == 3:
                record["turnover"] = None  # 触发 NOT NULL 违反
        return record, stats

    monkeypatch.setattr(FuturesTurnoverRepository, "_clean_row", patched_clean)

    with pytest.raises(sqlite3.IntegrityError):
        repo.import_rows(rows)

    # 事务回滚：第一批已写入的数据应被撤销
    assert repo.count() == 0


# ------------------------------------------------------------------ #
# 不剔除统计异常值：偏大成交额正常入库
# ------------------------------------------------------------------ #
def test_large_turnover_not_filtered(repo):
    rows = [
        _row(date="2024-01-01", turnover=0.5),
        _row(date="2024-01-02", turnover=6.48492119253),  # 超过 mean+3std，仍应入库
    ]
    stats = repo.import_rows(rows)
    assert stats["inserted"] == 2
    assert stats["skipped"] == 0
    assert repo.count() == 2
    assert math.isclose(
        repo.get_by_date("2024-01-02")["turnover"], 6.48492119253, rel_tol=1e-12
    )
