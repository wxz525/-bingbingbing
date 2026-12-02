"""WechatRepository 的单元测试（全部使用临时 SQLite 与临时 Excel，不接触 news.db）。"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

import openpyxl
import pytest

from app.data_cleaning import clean_text
from app.wechat_repository import WechatRepository


def _row(
    url: str = "https://mp.weixin.qq.com/s/default",
    date: str = "2024/1/2",
    title: str = "默认标题",
    party: str = "一瑜中的",
    **overrides,
) -> dict:
    row = {"日期": date, "链接": url, "文章标题": title, "相关方": party}
    row.update(overrides)
    return row


@pytest.fixture
def repo(tmp_path):
    repository = WechatRepository(tmp_path / "wechat.db")
    repository.init_schema()
    return repository


def _make_xlsx(
    path: Path,
    rows: list[list],
    sheet_name: str = "公众号",
    header: tuple = ("日期", "链接", "文章标题", "相关方"),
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
# 1. 建表及字段结构
# ------------------------------------------------------------------ #
def test_table_and_columns(repo):
    with repo._connect() as conn:
        cols = {r["name"]: r for r in conn.execute("PRAGMA table_info(wechat_articles)")}
    assert set(cols) == {"url", "publish_date", "title", "related_party", "created_at"}
    assert cols["url"]["pk"] == 1
    assert cols["publish_date"]["notnull"] == 1
    assert cols["title"]["notnull"] == 1
    assert cols["related_party"]["notnull"] == 1
    assert cols["created_at"]["notnull"] == 1


# ------------------------------------------------------------------ #
# 2. 三个索引存在
# ------------------------------------------------------------------ #
def test_three_indexes_exist(repo):
    with repo._connect() as conn:
        idxs = {
            r["name"]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='wechat_articles'"
            )
        }
    assert {"idx_wechat_publish_date", "idx_wechat_related_party", "idx_wechat_title"} <= idxs


# ------------------------------------------------------------------ #
# 3. URL 主键唯一约束
# ------------------------------------------------------------------ #
def test_url_primary_key_unique(repo):
    with repo._connect() as conn:
        conn.execute(
            "INSERT INTO wechat_articles (url, publish_date, title, related_party) "
            "VALUES ('u1', '2024-01-01', 't', 'p')"
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO wechat_articles (url, publish_date, title, related_party) "
                "VALUES ('u1', '2024-01-01', 't2', 'p')"
            )


# ------------------------------------------------------------------ #
# 4 & 5. 标题允许重复 / 不同 URL 同名标题均入库
# ------------------------------------------------------------------ #
def test_same_title_different_url_both_inserted(repo):
    rows = [_row(url="u1", title="同名标题"), _row(url="u2", title="同名标题")]
    stats = repo.import_rows(rows)
    assert stats["inserted"] == 2
    assert repo.count() == 2


# ------------------------------------------------------------------ #
# 6. 正常日期解析
# ------------------------------------------------------------------ #
def test_date_parsed_to_iso(repo):
    repo.import_rows([_row(url="u1", date="2024/1/2")])
    assert repo.get_by_url("u1")["publish_date"] == "2024-01-02"


def test_date_from_datetime_cell(repo):
    repo.import_rows([_row(url="u1", date=datetime(2024, 3, 4, 0, 0, 0))])
    assert repo.get_by_url("u1")["publish_date"] == "2024-03-04"


# ------------------------------------------------------------------ #
# 7. 非法日期跳过
# ------------------------------------------------------------------ #
def test_invalid_date_skipped(repo):
    stats = repo.import_rows([_row(url="u1", date="不是日期")])
    assert stats["skipped"] == 1
    assert stats["field_errors"].get("invalid_date") == 1
    assert repo.count() == 0


# ------------------------------------------------------------------ #
# 8. URL 空值跳过
# ------------------------------------------------------------------ #
def test_empty_url_skipped(repo):
    stats = repo.import_rows([_row(url="   ")])
    assert stats["skipped"] == 1
    assert stats["field_errors"].get("url_empty") == 1
    assert repo.count() == 0


# ------------------------------------------------------------------ #
# 9. 标题空值跳过
# ------------------------------------------------------------------ #
def test_empty_title_skipped(repo):
    stats = repo.import_rows([_row(url="u1", title="  ")])
    assert stats["skipped"] == 1
    assert stats["field_errors"].get("title_empty") == 1
    assert repo.count() == 0


# ------------------------------------------------------------------ #
# 10. 相关方空值跳过
# ------------------------------------------------------------------ #
def test_empty_related_party_skipped(repo):
    stats = repo.import_rows([_row(url="u1", party="")])
    assert stats["skipped"] == 1
    assert stats["field_errors"].get("related_party_empty") == 1
    assert repo.count() == 0


def test_multiple_field_errors_recorded(repo):
    stats = repo.import_rows([_row(url="", date="bad", title="", party="")])
    assert stats["skipped"] == 1
    errors = stats["field_errors"]
    assert errors.get("url_empty") == 1
    assert errors.get("invalid_date") == 1
    assert errors.get("title_empty") == 1
    assert errors.get("related_party_empty") == 1


# ------------------------------------------------------------------ #
# 11. URL 首尾空白清理（不修改路径/参数/大小写）
# ------------------------------------------------------------------ #
def test_url_only_trimmed_not_normalized(repo):
    raw = "  HTTPS://MP.WEIXIN.QQ.COM/S/AbC?x=1&y=2  "
    repo.import_rows([_row(url=raw)])
    stored = "HTTPS://MP.WEIXIN.QQ.COM/S/AbC?x=1&y=2"
    rec = repo.get_by_url(stored)
    assert rec is not None
    assert rec["url"] == stored  # 大小写、路径、参数原样保留，仅去首尾空白


# ------------------------------------------------------------------ #
# 12. 标题清洗（折叠空白、不裁剪）
# ------------------------------------------------------------------ #
def test_title_cleaned_not_truncated(repo):
    long_title = ("  这是   一个   很长的标题  " * 4)
    repo.import_rows([_row(url="u1", title=long_title)])
    rec = repo.get_by_url("u1")
    assert rec["title"] == clean_text(long_title)
    assert "  " not in rec["title"]  # 连续空白已折叠
    assert len(rec["title"]) == len(clean_text(long_title))  # 未被裁剪


# ------------------------------------------------------------------ #
# 13. 首次导入 inserted 数量正确
# ------------------------------------------------------------------ #
def test_first_import_inserted_count(repo):
    rows = [_row(url=f"u{i}") for i in range(10)]
    stats = repo.import_rows(rows)
    assert stats["inserted"] == 10
    assert stats["updated"] == 0
    assert stats["skipped"] == 0
    assert repo.count() == 10


# ------------------------------------------------------------------ #
# 14. 二次导入不新增
# ------------------------------------------------------------------ #
def test_second_import_no_insert(repo):
    rows = [_row(url=f"u{i}") for i in range(5)]
    repo.import_rows(rows)
    stats = repo.import_rows(rows)
    assert stats["inserted"] == 0
    assert stats["updated"] == 5
    assert repo.count() == 5


# ------------------------------------------------------------------ #
# 15. URL 冲突时更新其他字段
# ------------------------------------------------------------------ #
def test_conflict_updates_other_fields(repo):
    repo.import_rows([_row(url="u1", title="旧标题", party="一瑜中的", date="2024/1/1")])
    stats = repo.import_rows(
        [_row(url="u1", title="新标题", party="郭磊宏观茶座", date="2025/5/5")]
    )
    assert stats["inserted"] == 0
    assert stats["updated"] == 1
    rec = repo.get_by_url("u1")
    assert rec["title"] == "新标题"
    assert rec["related_party"] == "郭磊宏观茶座"
    assert rec["publish_date"] == "2025-05-05"


# ------------------------------------------------------------------ #
# 16. 更新时 created_at 保持不变
# ------------------------------------------------------------------ #
def test_created_at_kept_on_update(repo):
    url = "https://mp.weixin.qq.com/s/keep"
    repo.import_rows([_row(url=url, title="old")])
    with repo._connect() as conn:
        conn.execute(
            "UPDATE wechat_articles SET created_at='2020-01-01 00:00:00' WHERE url=?", (url,)
        )
    before = repo.get_by_url(url)["created_at"]
    assert before == "2020-01-01 00:00:00"

    stats = repo.import_rows([_row(url=url, title="new")])
    assert stats["inserted"] == 0
    assert stats["updated"] == 1

    after = repo.get_by_url(url)
    assert after["title"] == "new"
    assert after["created_at"] == before  # 首次入库时间不变


# ------------------------------------------------------------------ #
# 17. check_integrity 正常工作
# ------------------------------------------------------------------ #
def test_check_integrity_clean(repo):
    repo.import_rows([_row(url=f"u{i}") for i in range(3)])
    integrity = repo.check_integrity()
    assert integrity["total_rows"] == 3
    assert integrity["duplicate_url"] == 0
    assert integrity["null_url"] == 0
    assert integrity["null_publish_date"] == 0
    assert integrity["null_title"] == 0
    assert integrity["null_related_party"] == 0


# ------------------------------------------------------------------ #
# 18. news.db 路径保护
# ------------------------------------------------------------------ #
def test_news_db_guard():
    from app.scripts.import_wechat import _is_news_index_db

    assert _is_news_index_db(Path("data/.news-index/news.db")) is True
    assert _is_news_index_db(Path("data/.news-index/other.db")) is False
    assert _is_news_index_db(Path("data/other/news.db")) is False
    assert _is_news_index_db(Path("tmp/wechat.db")) is False


# ------------------------------------------------------------------ #
# 19. 数据库事务异常回滚
# ------------------------------------------------------------------ #
def test_transaction_rollback_on_db_error(repo, monkeypatch):
    """数据库级错误（NOT NULL 违反）发生在第二批时，整个事务应回滚。"""
    import app.wechat_repository as wr

    monkeypatch.setattr(wr, "_BATCH_SIZE", 2)
    rows = [_row(url=f"https://mp.weixin.qq.com/s/{i}") for i in range(5)]

    # 让第 3 行（落入第二批）产生 title 为 None 的记录，触发 NOT NULL 违反
    real_clean = WechatRepository._clean_row
    seen = {"n": 0}

    def patched_clean(self, row):
        seen["n"] += 1
        record, stats = real_clean(self, row)
        if seen["n"] == 3 and record is not None:
            record["title"] = None
        return record, stats

    monkeypatch.setattr(WechatRepository, "_clean_row", patched_clean)

    with pytest.raises(sqlite3.IntegrityError):
        repo.import_rows(rows)

    # 事务回滚：第一批已写入的数据应被撤销
    assert repo.count() == 0


# ------------------------------------------------------------------ #
# Excel 导入：表头 / 工作表校验 + 流式读取
# ------------------------------------------------------------------ #
def test_import_from_excel_wrong_sheet_raises(tmp_path):
    xlsx = tmp_path / "bad_sheet.xlsx"
    _make_xlsx(xlsx, [[datetime(2024, 1, 1), "u1", "t", "p"]], sheet_name="其他")
    repository = WechatRepository(tmp_path / "w.db")
    repository.init_schema()
    with pytest.raises(ValueError, match="未找到预期工作表"):
        repository.import_from_excel(xlsx)


def test_import_from_excel_wrong_header_raises(tmp_path):
    xlsx = tmp_path / "bad_header.xlsx"
    _make_xlsx(
        xlsx,
        [[datetime(2024, 1, 1), "u1", "t"]],
        header=("日期", "链接", "文章标题"),  # 缺少相关方
    )
    repository = WechatRepository(tmp_path / "w.db")
    repository.init_schema()
    with pytest.raises(ValueError, match="表头不匹配"):
        repository.import_from_excel(xlsx)


def test_import_from_excel_roundtrip(tmp_path):
    xlsx = tmp_path / "ok.xlsx"
    _make_xlsx(
        xlsx,
        [
            [datetime(2024, 1, 2), "https://mp.weixin.qq.com/s/a", "标题A", "一瑜中的"],
            [datetime(2024, 1, 3), "https://mp.weixin.qq.com/s/b", "标题B", "郭磊宏观茶座"],
        ],
    )
    repository = WechatRepository(tmp_path / "w.db")
    repository.init_schema()
    stats = repository.import_from_excel(xlsx)
    assert stats["inserted"] == 2
    assert stats["skipped"] == 0
    assert repository.count() == 2
    assert repository.get_by_url("https://mp.weixin.qq.com/s/a")["publish_date"] == "2024-01-02"
