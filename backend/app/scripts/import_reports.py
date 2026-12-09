"""全球资金研报导入脚本：将研报目录下全部 Markdown 文件完整导入 SQLite。

幂等：重复执行不产生重复记录（research_reports 以 relative_path 唯一，冲突更新）。
每个文件记录 SHA-256 哈希与导入统计。

用法：
    python -m app.scripts.import_reports --db <db路径> [--data-dir <研报目录>]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path

from app.config import get_settings
from app.news_repository import SummaryRepository

_NAME_PATTERN = re.compile(r"^(\d{4}-\d{2}-\d{2})-(.+)$")


def sha256_of_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def parse_name(stem: str) -> tuple[str | None, str | None, str | None]:
    """解析文件名，返回 (date, institution, title)。无法解析的置 None。"""
    match = _NAME_PATTERN.match(stem)
    if match:
        date_text, rest = match.group(1), match.group(2)
    else:
        return None, None, stem
    parts = rest.split("-", 1)
    if len(parts) == 2:
        return date_text, parts[0], parts[1]
    return date_text, None, rest


def load_tags(data_dir: Path) -> dict[str, dict]:
    tag_file = data_dir / "summaries_tags.json"
    if not tag_file.exists():
        return {}
    try:
        return json.loads(tag_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def import_reports(db_path: Path, data_dir: Path) -> dict[str, object]:
    repository = SummaryRepository(db_path)
    repository.init_schema()

    if not data_dir.exists():
        raise FileNotFoundError(f"研报目录不存在: {data_dir}")

    tags = load_tags(data_dir)
    files = sorted(data_dir.rglob("*.md"))

    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")

    file_stats: list[dict[str, object]] = []
    imported = 0
    skipped = 0
    skipped_samples: list[str] = []

    try:
        with conn:
            for path in files:
                relative_path = path.relative_to(data_dir).as_posix()
                name = path.name
                started_at = datetime.now().isoformat(timespec="seconds")
                try:
                    raw = path.read_bytes()
                except OSError as error:
                    skipped += 1
                    _record(skipped_samples, f"{relative_path}: 读取失败 {error}")
                    continue

                try:
                    content = raw.decode("utf-8-sig")
                    encoding = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
                except UnicodeDecodeError:
                    skipped += 1
                    _record(skipped_samples, f"{relative_path}: 编码异常")
                    continue

                file_hash = sha256_of_bytes(raw)
                date_text, institution, title = parse_name(path.stem)
                tag = tags.get(name, {})
                topics = list(tag.get("topics", []))
                market_level = tag.get("market_level")
                sentiment = tag.get("sentiment")

                conn.execute(
                    """
                    INSERT INTO research_reports (
                        name, relative_path, title, report_date, institution, content,
                        content_hash, file_size, encoding, topics, market_level, sentiment, imported_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(relative_path) DO UPDATE SET
                        name = excluded.name,
                        title = excluded.title,
                        report_date = excluded.report_date,
                        institution = excluded.institution,
                        content = excluded.content,
                        content_hash = excluded.content_hash,
                        file_size = excluded.file_size,
                        encoding = excluded.encoding,
                        topics = excluded.topics,
                        market_level = excluded.market_level,
                        sentiment = excluded.sentiment,
                        imported_at = excluded.imported_at
                    """,
                    (
                        name,
                        relative_path,
                        title,
                        date_text,
                        institution,
                        content,
                        file_hash,
                        len(raw),
                        encoding,
                        json.dumps(topics, ensure_ascii=False),
                        market_level,
                        sentiment,
                        started_at,
                    ),
                )

                finished_at = datetime.now().isoformat(timespec="seconds")
                conn.execute(
                    """
                    INSERT INTO import_log (source_file, file_hash, raw_count, valid_count, imported_count, skipped_count, started_at, finished_at, status)
                    VALUES (?, ?, 1, 1, 1, 0, ?, ?, 'success')
                    """,
                    (relative_path, file_hash, started_at, finished_at),
                )

                imported += 1
                file_stats.append(
                    {
                        "name": name,
                        "relative_path": relative_path,
                        "date": date_text,
                        "institution": institution,
                        "size": len(raw),
                    }
                )
    finally:
        conn.close()

    return {
        "file_count": len(files),
        "imported": imported,
        "skipped": skipped,
        "skipped_samples": skipped_samples,
        "files": file_stats,
    }


def _record(samples: list[str], text: str) -> None:
    if len(samples) < 10:
        samples.append(text)


def main() -> None:
    parser = argparse.ArgumentParser(description="导入全球资金研报到 SQLite")
    parser.add_argument("--db", required=True, help="目标 SQLite 数据库路径")
    parser.add_argument("--data-dir", default=None, help="研报目录（默认取配置 summary_data_path）")
    args = parser.parse_args()

    db_path = Path(args.db)
    data_dir = Path(args.data_dir) if args.data_dir else get_settings().summary_data_path

    result = import_reports(db_path, data_dir)

    print(f"扫描文件数: {result['file_count']}")
    print(f"成功导入数: {result['imported']}")
    print(f"跳过数:     {result['skipped']}")
    for sample in result["skipped_samples"]:  # type: ignore[union-attr]
        print(f"  - {sample}")


if __name__ == "__main__":
    main()
