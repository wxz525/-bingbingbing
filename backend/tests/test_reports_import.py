"""全球资金研报导入测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.news_repository import SummaryRepository
from app.scripts.import_reports import import_reports


def write_report(data_dir: Path, relative_path: str, content: str, encoding: str = "utf-8") -> Path:
    path = data_dir / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    if encoding == "utf-8-sig":
        path.write_bytes(b"\xef\xbb\xbf" + content.encode("utf-8"))
    else:
        path.write_bytes(content.encode("utf-8"))
    return path


def _build(tmp_path: Path, data_dir: Path) -> dict:
    db = tmp_path / "reports.db"
    return import_reports(db, data_dir)


def test_import_normal(tmp_path: Path) -> None:
    data_dir = tmp_path / "reports"
    write_report(data_dir, "2024-05-01-机构A-标题一.md", "# 标题\n\n正文内容\n")
    write_report(data_dir, "2024-05-02-机构B-标题二.md", "## 另一篇\n- 列表项\n")

    result = _build(tmp_path, data_dir)
    assert result["file_count"] == 2
    assert result["imported"] == 2
    assert result["skipped"] == 0


def test_import_recursive_subdirs(tmp_path: Path) -> None:
    data_dir = tmp_path / "reports"
    write_report(data_dir, "2024-05-01-机构A-顶层.md", "a")
    write_report(data_dir, "sub/2024-05-02-机构B-子目录.md", "b")

    result = _build(tmp_path, data_dir)
    assert result["file_count"] == 2
    assert result["imported"] == 2


def test_import_bom_encoding(tmp_path: Path) -> None:
    data_dir = tmp_path / "reports"
    write_report(data_dir, "2024-05-01-机构A-BOM文件.md", "带 BOM 的内容", encoding="utf-8-sig")

    result = _build(tmp_path, data_dir)
    assert result["imported"] == 1

    repo = SummaryRepository(tmp_path / "reports.db")
    item = repo.get_summary("2024-05-01-机构A-BOM文件.md")
    assert item is not None
    assert item["content"] == "带 BOM 的内容"


def test_import_full_content_preserved(tmp_path: Path) -> None:
    data_dir = tmp_path / "reports"
    content = "# 标题\n\n## 小节\n\n1. 有序列表\n2. 第二项\n\n> 引用\n\n```python\nprint('code')\n```\n\n| 列1 | 列2 |\n|---|---|\n| a | b |\n"
    write_report(data_dir, "2024-05-01-机构A-完整正文.md", content)

    _build(tmp_path, data_dir)
    repo = SummaryRepository(tmp_path / "reports.db")
    item = repo.get_summary("2024-05-01-机构A-完整正文.md")
    assert item is not None
    assert item["content"] == content


def test_import_same_name_different_path(tmp_path: Path) -> None:
    data_dir = tmp_path / "reports"
    write_report(data_dir, "sub1/2024-05-01-机构A-同名.md", "内容一")
    write_report(data_dir, "sub2/2024-05-01-机构A-同名.md", "内容二")

    result = _build(tmp_path, data_dir)
    assert result["imported"] == 2


def test_import_same_day_multiple(tmp_path: Path) -> None:
    data_dir = tmp_path / "reports"
    write_report(data_dir, "2024-05-01-机构A-第一篇.md", "a")
    write_report(data_dir, "2024-05-01-机构B-第二篇.md", "b")
    write_report(data_dir, "2024-05-01-机构C-第三篇.md", "c")

    result = _build(tmp_path, data_dir)
    assert result["imported"] == 3


def test_import_same_content_different_file(tmp_path: Path) -> None:
    data_dir = tmp_path / "reports"
    write_report(data_dir, "2024-05-01-机构A-文件甲.md", "相同内容")
    write_report(data_dir, "2024-05-02-机构B-文件乙.md", "相同内容")

    result = _build(tmp_path, data_dir)
    assert result["imported"] == 2


def test_import_missing_title(tmp_path: Path) -> None:
    data_dir = tmp_path / "reports"
    write_report(data_dir, "2024-05-01-机构A.md", "无标题")  # 无 "-标题" 部分

    _build(tmp_path, data_dir)
    repo = SummaryRepository(tmp_path / "reports.db")
    item = repo.get_summary("2024-05-01-机构A.md")
    assert item is not None
    assert item["title"] == "机构A"  # 整个 rest 作为 title


def test_import_unparseable_date(tmp_path: Path) -> None:
    data_dir = tmp_path / "reports"
    write_report(data_dir, "无日期文件-机构A-标题.md", "无日期")

    _build(tmp_path, data_dir)
    repo = SummaryRepository(tmp_path / "reports.db")
    item = repo.get_summary("无日期文件-机构A-标题.md")
    assert item is not None
    assert item["date"] is None


def test_import_idempotent(tmp_path: Path) -> None:
    data_dir = tmp_path / "reports"
    write_report(data_dir, "2024-05-01-机构A-标题.md", "内容")

    db = tmp_path / "reports.db"
    import_reports(db, data_dir)
    first = SummaryRepository(db)._load()
    import_reports(db, data_dir)
    second = SummaryRepository(db)._load()

    assert len(first) == 1
    assert len(second) == 1


def test_import_content_update(tmp_path: Path) -> None:
    data_dir = tmp_path / "reports"
    path = write_report(data_dir, "2024-05-01-机构A-标题.md", "旧内容")

    db = tmp_path / "reports.db"
    import_reports(db, data_dir)
    repo = SummaryRepository(db)
    assert repo.get_summary("2024-05-01-机构A-标题.md")["content"] == "旧内容"

    path.write_text("新内容", encoding="utf-8")
    import_reports(db, data_dir)
    assert repo.get_summary("2024-05-01-机构A-标题.md")["content"] == "新内容"


def test_import_rollback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "reports"
    write_report(data_dir, "2024-05-01-机构A-标题.md", "内容")

    db = tmp_path / "reports.db"

    def boom(path: Path) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr("app.scripts.import_reports.Path.read_bytes", boom)

    with pytest.raises(RuntimeError):
        import_reports(db, data_dir)

    assert SummaryRepository(db)._load() == []


def test_import_manifest_fallback_when_walk_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """目录枚举返回 EIO（Docker Desktop 超长文件名）时，按 summaries_tags.json 清单补齐。"""
    data_dir = tmp_path / "reports"
    write_report(data_dir, "2024-05-01-机构A-标题一.md", "内容一")
    write_report(data_dir, "2024-05-02-机构B-标题二.md", "内容二")
    (data_dir / "summaries_tags.json").write_text(
        '{"2024-05-01-机构A-标题一.md": {}, "2024-05-02-机构B-标题二.md": {}}', encoding="utf-8"
    )

    def broken_walk(root: str, onerror=None, **kwargs):
        if onerror is not None:
            onerror(OSError(5, "Input/output error", str(root)))
        return iter(())

    monkeypatch.setattr("app.scripts.import_reports.os.walk", broken_walk)

    result = import_reports(tmp_path / "reports.db", data_dir)

    assert result["used_manifest"] is True
    assert len(result["enumeration_errors"]) == 1
    assert result["file_count"] == 2
    assert result["imported"] == 2


def test_import_skips_unreadable_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """单个文件不可读（如文件名超过 NAME_MAX）时跳过并记录，其余文件正常导入。"""
    data_dir = tmp_path / "reports"
    write_report(data_dir, "2024-05-01-机构A-正常.md", "正常内容")
    write_report(data_dir, "2024-05-02-机构B-超长.md", "超长文件名内容")

    original = Path.read_bytes

    def read_bytes(self: Path) -> bytes:
        if self.name.endswith("超长.md"):
            raise OSError(36, "File name too long")
        return original(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)

    result = import_reports(tmp_path / "reports.db", data_dir)

    assert result["imported"] == 1
    assert result["skipped"] == 1
    assert "读取失败" in result["skipped_samples"][0]
