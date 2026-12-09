"""SummaryRepository（SQLite 版）测试。"""

from __future__ import annotations

from pathlib import Path

from app.news_repository import SummaryRepository
from app.scripts.import_reports import import_reports
from test_reports_import import write_report


def _build(tmp_path: Path) -> SummaryRepository:
    data_dir = tmp_path / "reports"
    write_report(data_dir, "2024-05-01-机构A-标题一.md", "正文一")
    write_report(data_dir, "2024-05-03-机构B-标题二.md", "正文二")
    write_report(data_dir, "2024-05-02-机构C-标题三.md", "正文三")
    db = tmp_path / "reports.db"
    import_reports(db, data_dir)
    return SummaryRepository(db)


def test_list_summaries(tmp_path: Path) -> None:
    repo = _build(tmp_path)
    rows, total = repo.list_summaries(None, [], None, None, None, None, 1, 10)
    assert total == 3
    assert len(rows) == 3


def test_list_default_sort_desc_by_date(tmp_path: Path) -> None:
    repo = _build(tmp_path)
    rows, _ = repo.list_summaries(None, [], None, None, None, None, 1, 10)
    dates = [row["date"] for row in rows]
    assert dates == ["2024-05-03", "2024-05-02", "2024-05-01"]


def test_get_summary(tmp_path: Path) -> None:
    repo = _build(tmp_path)
    item = repo.get_summary("2024-05-01-机构A-标题一.md")
    assert item is not None
    assert item["title"] == "标题一"
    assert item["institution"] == "机构A"
    assert item["date"] == "2024-05-01"
    assert item["content"] == "正文一"


def test_get_summary_not_found(tmp_path: Path) -> None:
    repo = _build(tmp_path)
    assert repo.get_summary("不存在.md") is None


def test_date_filter(tmp_path: Path) -> None:
    repo = _build(tmp_path)
    rows, total = repo.list_summaries(None, [], None, None, "2024-05-02", "2024-05-03", 1, 10)
    assert total == 2


def test_keyword_search(tmp_path: Path) -> None:
    repo = _build(tmp_path)
    rows, total = repo.list_summaries("标题一", [], None, None, None, None, 1, 10)
    assert total == 1
    assert rows[0]["title"] == "标题一"


def test_pagination(tmp_path: Path) -> None:
    repo = _build(tmp_path)
    rows, total = repo.list_summaries(None, [], None, None, None, None, 1, 2)
    assert total == 3
    assert len(rows) == 2
    rows2, _ = repo.list_summaries(None, [], None, None, None, None, 2, 2)
    assert len(rows2) == 1


def test_empty_result(tmp_path: Path) -> None:
    repo = _build(tmp_path)
    rows, total = repo.list_summaries("不存在的关键词", [], None, None, None, None, 1, 10)
    assert total == 0
    assert rows == []


def test_items_matching(tmp_path: Path) -> None:
    repo = _build(tmp_path)
    items = repo.items_matching(None, "2024-05-02", None)
    assert len(items) == 2  # 05-02 和 05-03


def test_empty_db(tmp_path: Path) -> None:
    repo = SummaryRepository(tmp_path / "missing.db")
    assert repo._load() == []
    assert repo.get_summary("任意.md") is None
    rows, total = repo.list_summaries(None, [], None, None, None, None, 1, 10)
    assert rows == [] and total == 0


def test_file_db_consistency(tmp_path: Path) -> None:
    data_dir = tmp_path / "reports"
    path = write_report(data_dir, "2024-05-01-机构A-标题.md", "一致性正文内容")
    db = tmp_path / "reports.db"
    import_reports(db, data_dir)

    repo = SummaryRepository(db)
    item = repo.get_summary("2024-05-01-机构A-标题.md")
    raw_content = path.read_text(encoding="utf-8")
    assert item is not None
    assert item["content"] == raw_content
