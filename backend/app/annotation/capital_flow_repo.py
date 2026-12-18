"""资金流摘要仓库：读取 data/全球资金信息摘要/ 下的 Markdown + summaries_tags.json。
这是**内部标注专用**的只读服务，不复用 news_repository（后者依赖 research_reports SQLite 表，
本机未导入）。资金流摘要直接从 Markdown 文件 + tags JSON 加载，按日期/关键字过滤。
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Iterable

logger = logging.getLogger(__name__)

_CAPITAL_FLOW_DIR = Path(__file__).resolve().parents[4] / "data" / "全球资金信息摘要"
_TAGS_FILE = _CAPITAL_FLOW_DIR / "summaries_tags.json"
_FILENAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})-(机构[A-Z])-(.+)\.md$")


@dataclass
class CapitalFlowSummary:
    name: str           # 完整文件名
    date: str           # YYYY-MM-DD
    institution: str    # 机构代号 机构A/机构B ...
    title: str          # 标题（文件名去日期+机构）
    content: str        # 原文正文
    topics: list[str]
    market_level: str | None
    sentiment: str | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class CapitalFlowRepository:
    _instance: "CapitalFlowRepository | None" = None

    def __init__(self, base_dir: Path | None = None):
        self._dir = base_dir or _CAPITAL_FLOW_DIR
        self._tags: dict[str, dict[str, Any]] = {}
        self._items: list[CapitalFlowSummary] = []
        self._loaded = False

    @classmethod
    def instance(cls) -> "CapitalFlowRepository":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    # ---------- 加载 ----------
    def load(self) -> list[CapitalFlowSummary]:
        if self._loaded:
            return self._items
        self._tags = self._load_tags()
        items: list[CapitalFlowSummary] = []
        if not self._dir.exists():
            logger.warning("资金流摘要目录不存在: %s", self._dir)
            self._loaded = True
            return items
        for path in sorted(self._dir.glob("*.md")):
            m = _FILENAME_RE.match(path.name)
            if not m:
                continue
            date_str, institution, title = m.groups()
            tags = self._tags.get(path.name, {})
            try:
                content = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                content = path.read_text(encoding="gbk", errors="replace")
            items.append(
                CapitalFlowSummary(
                    name=path.name,
                    date=date_str,
                    institution=institution,
                    title=title,
                    content=content,
                    topics=list(tags.get("topics") or []),
                    market_level=tags.get("market_level"),
                    sentiment=tags.get("sentiment"),
                )
            )
        items.sort(key=lambda x: (x.date, x.name), reverse=True)
        self._items = items
        self._loaded = True
        logger.info("加载资金流摘要 %d 条 (目录 %s)", len(items), self._dir)
        return items

    def _load_tags(self) -> dict[str, dict[str, Any]]:
        import json
        if not _TAGS_FILE.exists():
            return {}
        try:
            with _TAGS_FILE.open("r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as exc:  # pragma: no cover
            logger.warning("summaries_tags.json 解析失败: %s", exc)
            return {}

    # ---------- 查询 ----------
    def list(
        self,
        keyword: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        topics: Iterable[str] | None = None,
        page: int = 1,
        page_size: int = 50,
    ) -> tuple[list[CapitalFlowSummary], int]:
        items = list(self.load())
        if keyword:
            kw = keyword.lower()
            items = [
                i for i in items
                if kw in i.title.lower()
                or kw in i.institution.lower()
                or kw in i.content.lower()
            ]
        if start_date:
            items = [i for i in items if i.date >= start_date]
        if end_date:
            items = [i for i in items if i.date <= end_date]
        if topics:
            tset = {t.strip() for t in topics if t.strip()}
            if tset:
                items = [i for i in items if tset.intersection(i.topics)]
        total = len(items)
        start = max(0, (page - 1) * page_size)
        return items[start : start + page_size], total

    def get(self, name: str) -> CapitalFlowSummary | None:
        for item in self.load():
            if item.name == name:
                return item
        return None

    def nearby(self, date: str, days: int = 7, limit: int = 5) -> list[CapitalFlowSummary]:
        """按日期找附近的资金流原文（用于日历事件详情联动）。"""
        from datetime import date as _date, timedelta
        try:
            anchor = _date.fromisoformat(date[:10])
        except ValueError:
            return []
        start = (anchor - timedelta(days=days)).isoformat()
        end = (anchor + timedelta(days=days)).isoformat()
        items = self.load()
        matched = [i for i in items if start <= i.date <= end]

        def _distance(item: CapitalFlowSummary) -> int:
            try:
                d = _date.fromisoformat(item.date)
                return abs((d - anchor).days)
            except ValueError:
                return 9999

        matched.sort(key=_distance)
        return matched[:limit]
