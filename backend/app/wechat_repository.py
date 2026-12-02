"""微信公众号文章数据接入 Repository。

基于 SQLite 单表存储公众号文章元数据（wechat_articles），以文章 URL 作为
稳定主键实现幂等导入：URL 全唯一、跨批次一致，重复导入走 ON CONFLICT DO UPDATE，
且不更新 created_at，保证首次入库时间不变。

设计约束（来自数据质量分析报告）：
- URL 是唯一主键，不使用自增 ID。
- 不按标题去重；不同 URL 的同名文章全部保留。
- 不拆分 related_party，不擅自建立主体映射。
- 不需要宽转长（源文件已是扁平长表）。
- URL / publish_date / title / related_party 清洗后为空的记录跳过，计入 skipped，
  并记录字段级异常原因与有限样例；单条坏记录不影响整份 Excel。
- 数据库级错误回滚整个事务并向上抛出。
"""
from __future__ import annotations

import sqlite3
import time
from collections import Counter
from pathlib import Path
from typing import Any, Iterator

from app.data_cleaning import clean_text, parse_date

_BATCH_SIZE = 500

_EXPECTED_SHEET = "公众号"
_EXPECTED_HEADER = ("日期", "链接", "文章标题", "相关方")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS wechat_articles (
    url           TEXT PRIMARY KEY,
    publish_date  TEXT NOT NULL,
    title         TEXT NOT NULL,
    related_party TEXT NOT NULL,
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_wechat_publish_date ON wechat_articles(publish_date);
CREATE INDEX IF NOT EXISTS idx_wechat_related_party ON wechat_articles(related_party);
CREATE INDEX IF NOT EXISTS idx_wechat_title ON wechat_articles(title);
"""

# 注意：UPDATE 集合不包含 created_at，冲突更新时保留首次入库时间
_UPSERT = """
INSERT INTO wechat_articles (url, publish_date, title, related_party)
VALUES (?, ?, ?, ?)
ON CONFLICT(url) DO UPDATE SET
    publish_date  = excluded.publish_date,
    title         = excluded.title,
    related_party = excluded.related_party
"""

_MAX_SKIPPED_SAMPLES = 20


class WechatRepository:
    """微信公众号文章的 SQLite 读写。"""

    def __init__(self, db_path: str | Path) -> None:
        self._db_path = str(db_path)

    # ------------------------------------------------------------------ #
    # 连接 / 建表
    # ------------------------------------------------------------------ #
    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._db_path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def init_schema(self) -> None:
        with self._connect() as connection:
            connection.executescript(_SCHEMA)

    # ------------------------------------------------------------------ #
    # 字段清洗（静态，便于单测）
    # ------------------------------------------------------------------ #
    @staticmethod
    def _clean_url(value: Any) -> str:
        """URL 仅清理首尾空白，不修改路径、参数或大小写。"""
        if value is None:
            return ""
        return str(value).strip()

    def _clean_row(self, row: dict) -> tuple[dict | None, dict]:
        """清洗单行，返回 (记录 dict 或 None, 统计 dict)。

        任一必填字段清洗后为空 / 非法则整条跳过，reasons 收集全部异常原因，
        供字段级统计使用。
        """
        reasons: list[str] = []

        url = self._clean_url(row.get("链接"))
        if not url:
            reasons.append("url_empty")

        parsed_date = parse_date(row.get("日期"))
        publish_date = parsed_date.isoformat() if parsed_date is not None else None
        if publish_date is None:
            reasons.append("invalid_date")

        title = clean_text(row.get("文章标题"))
        if not title:
            reasons.append("title_empty")

        related_party = clean_text(row.get("相关方"))
        if not related_party:
            reasons.append("related_party_empty")

        stats: dict[str, Any] = {
            "reasons": reasons,
            "url_raw": self._clean_url(row.get("链接")) or None,
            "title_raw": clean_text(row.get("文章标题")) or None,
        }
        if reasons:
            return None, stats

        record = {
            "url": url,
            "publish_date": publish_date,
            "title": title,
            "related_party": related_party,
        }
        return record, stats

    # ------------------------------------------------------------------ #
    # 导入
    # ------------------------------------------------------------------ #
    def import_from_excel(self, excel_path: str | Path) -> dict[str, Any]:
        """直接用 openpyxl 只读模式逐行流式读取，不把整份文件转为大 list。"""
        try:
            import openpyxl
        except ImportError as exc:  # pragma: no cover - 依赖缺失时给出明确提示
            raise ImportError("读取 Excel 需要 openpyxl，请先执行：pip install openpyxl") from exc

        workbook = openpyxl.load_workbook(excel_path, read_only=True, data_only=True)
        try:
            if _EXPECTED_SHEET not in workbook.sheetnames:
                raise ValueError(
                    f"未找到预期工作表 '{_EXPECTED_SHEET}'，实际工作表: {workbook.sheetnames}"
                )
            worksheet = workbook[_EXPECTED_SHEET]
            row_iter = worksheet.iter_rows(values_only=True)
            header = next(row_iter, None)
            if header is None:
                raise ValueError(f"工作表 '{_EXPECTED_SHEET}' 为空，无表头")
            header_keys = tuple(
                clean_text(cell) if cell is not None else "" for cell in header
            )
            if header_keys != _EXPECTED_HEADER:
                raise ValueError(
                    f"表头不匹配，预期 {_EXPECTED_HEADER}，实际 {header_keys}"
                )

            def gen() -> Iterator[dict]:
                for row in row_iter:
                    if row is None:
                        continue
                    # 跳过整行空值（防御性）
                    if all(
                        cell is None or (isinstance(cell, str) and cell.strip() == "")
                        for cell in row
                    ):
                        continue
                    yield dict(zip(header_keys, row))

            result = self._import(gen())
        finally:
            workbook.close()

        result["excel_path"] = str(excel_path)
        result["sheet_name"] = _EXPECTED_SHEET
        return result

    def import_rows(self, rows: list[dict] | Iterator[dict]) -> dict[str, Any]:
        """从内存行导入（供单元测试使用），行格式与 Excel 表头一致。"""
        return self._import(iter(rows))

    def _import(self, row_iter: Iterator[dict]) -> dict[str, Any]:
        started = time.perf_counter()

        total = 0
        processed = 0
        reason_counter: Counter = Counter()
        skipped_samples: list[dict] = []

        before = self.count()
        with self._connect() as connection:
            batch: list[tuple] = []
            for row in row_iter:
                total += 1
                record, stats = self._clean_row(row)
                if record is None:
                    for reason in stats["reasons"]:
                        reason_counter[reason] += 1
                    if len(skipped_samples) < _MAX_SKIPPED_SAMPLES:
                        skipped_samples.append(
                            {
                                "reasons": stats["reasons"],
                                "url": stats["url_raw"],
                                "title": stats["title_raw"],
                            }
                        )
                    continue
                processed += 1
                batch.append(
                    (
                        record["url"],
                        record["publish_date"],
                        record["title"],
                        record["related_party"],
                    )
                )
                if len(batch) >= _BATCH_SIZE:
                    connection.executemany(_UPSERT, batch)
                    batch.clear()
            if batch:
                connection.executemany(_UPSERT, batch)
        # with 块正常退出即提交；异常则由 sqlite3 连接上下文回滚并向上抛出

        after = self.count()
        inserted = after - before
        updated = processed - inserted
        skipped = total - processed

        return {
            "total_rows": total,
            "processed": processed,
            "inserted": inserted,
            "updated": updated,
            "skipped": skipped,
            "field_errors": dict(reason_counter),
            "skipped_samples": skipped_samples,
            "elapsed_seconds": round(time.perf_counter() - started, 3),
        }

    # ------------------------------------------------------------------ #
    # 查询 / 计数 / 完整性
    # ------------------------------------------------------------------ #
    def count(self) -> int:
        with self._connect() as connection:
            exists = connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='wechat_articles'"
            ).fetchone()
            if not exists:
                return 0
            return connection.execute("SELECT COUNT(*) FROM wechat_articles").fetchone()[0]

    def get_by_url(self, url: str) -> dict | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM wechat_articles WHERE url = ?", (url,)
            ).fetchone()
        return dict(row) if row else None

    @staticmethod
    def _build_filters(
        start: str | None,
        end: str | None,
        related_party: str | None,
        title: str | None,
    ) -> tuple[list[str], list[Any]]:
        """构造文章过滤条件，返回 (conditions, params)，供查询与计数复用。"""
        conditions: list[str] = []
        params: list[Any] = []
        if start:
            conditions.append("publish_date >= ?")
            params.append(start)
        if end:
            conditions.append("publish_date <= ?")
            params.append(end)
        if related_party:
            conditions.append("related_party = ?")
            params.append(related_party)
        if title:
            conditions.append("title LIKE ?")
            params.append(f"%{title}%")
        return conditions, params

    def query_articles(
        self,
        start: str | None = None,
        end: str | None = None,
        related_party: str | None = None,
        title: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict]:
        """按日期 / 相关方 / 标题分页查询文章，按发布日期倒序。"""
        conditions, params = self._build_filters(start, end, related_party, title)
        sql = "SELECT * FROM wechat_articles"
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        sql += " ORDER BY publish_date DESC LIMIT ? OFFSET ?"
        params = params + [limit, offset]
        with self._connect() as connection:
            rows = connection.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def count_articles(
        self,
        start: str | None = None,
        end: str | None = None,
        related_party: str | None = None,
        title: str | None = None,
    ) -> int:
        """返回符合过滤条件的文章总数（供分页 total 使用）。"""
        conditions, params = self._build_filters(start, end, related_party, title)
        sql = "SELECT COUNT(*) FROM wechat_articles"
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        with self._connect() as connection:
            return connection.execute(sql, params).fetchone()[0]

    def check_integrity(self) -> dict[str, int]:
        with self._connect() as connection:
            total = connection.execute("SELECT COUNT(*) FROM wechat_articles").fetchone()[0]
            duplicate_url = connection.execute(
                "SELECT COUNT(*) FROM (SELECT url FROM wechat_articles "
                "GROUP BY url HAVING COUNT(*) > 1)"
            ).fetchone()[0]
            null_url = connection.execute(
                "SELECT COUNT(*) FROM wechat_articles WHERE url IS NULL OR url = ''"
            ).fetchone()[0]
            null_date = connection.execute(
                "SELECT COUNT(*) FROM wechat_articles "
                "WHERE publish_date IS NULL OR publish_date = ''"
            ).fetchone()[0]
            null_title = connection.execute(
                "SELECT COUNT(*) FROM wechat_articles WHERE title IS NULL OR title = ''"
            ).fetchone()[0]
            null_party = connection.execute(
                "SELECT COUNT(*) FROM wechat_articles "
                "WHERE related_party IS NULL OR related_party = ''"
            ).fetchone()[0]
        return {
            "total_rows": total,
            "duplicate_url": duplicate_url,
            "null_url": null_url,
            "null_publish_date": null_date,
            "null_title": null_title,
            "null_related_party": null_party,
        }
