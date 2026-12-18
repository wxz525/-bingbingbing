"""宏观事件标注业务逻辑（v2）。

核心约束：
- 已确认（confirmed）标签不得被规则或模型建议覆盖；建议只写入
  ``macro_model_prediction``，人工标签的修改必须产生新版本并留审计。
- 只有 confirmed 样本能进入训练集。
- 状态流转必须遵循 ``spec.ALLOWED_TRANSITIONS``。
- 保存使用乐观锁（version），并支持任务领取、双人独立标注与仲裁。
- 时间字段不伪造：缺失/非法 ``release_at`` 的样本在训练中被排除并报告。
"""
from __future__ import annotations

import csv
import io
import json
import random
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any, Iterable

from app.annotation.capital_flow_repo import CapitalFlowRepository
from app.annotation.model import (
    CONFIDENCE_SOURCE,
    FEATURE_VERSION,
    predict_with_artifact,
    run_training,
)
from app.annotation.numeric import REVERSE_INDICATORS, normalize_timestamp
from app.annotation.repository import AnnotationRepository, utc_now_iso
from app.annotation.spec import (
    ALLOWED_TRANSITIONS,
    ANNOTATE_ACTIONS,
    ANNOTATOR_ROLES,
    AnnotationStatus,
    AssetClass,
    Confidence,
    Direction,
    EventType,
    Horizon,
    Importance,
    LABELS,
    MacroMeaning,
    MODEL_TARGETS,
    REVIEW_ACTIONS,
    REVIEWER_ROLES,
    SCORE_MAX,
    SCORE_MIN,
    SPEC_VERSION,
    Sentiment,
    TRAINABLE_STATUSES,
    allowed_next_statuses,
    is_valid_score,
)
from app.annotation.tagger import extract_period, rule_suggest
from app.calendar_repository import CalendarRepository
from app.errors import ApiError
from app.news_repository import NewsIndexRepository, SummaryRepository

__all__ = ["AnnotationService", "SPEC_VERSION"]

# 单次返回上限，避免全量数据无限制下发
MAX_PAGE_SIZE = 500
MAX_EXPORT_ROWS = 20000

# 关键比对字段（用于分歧统计与一致性）
COMPARE_SINGLE_FIELDS = ("event_type", "sentiment", "horizon", "importance")
COMPARE_ASSETS = ("equity", "bond", "fx", "commodity")

# ---------------------------------------------------------------- 精选资讯采样
# 每类抽取条数；总条数 = 类别数 × NEWS_SAMPLE_PER_CATEGORY
NEWS_SAMPLE_PER_CATEGORY = 10
# 分类判定按此顺序执行（先命中先归类），关键词作用于真实新闻标题
NEWS_CATEGORIES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("compliance", "合规相关信息", (
        "违规", "处罚", "立案", "调查", "监管函", "问询函", "警示函", "警示",
        "处分", "诉讼", "仲裁", "责令改正", "纪律处分",
    )),
    ("policy", "行业政策新规", (
        "政策", "新规", "条例", "办法", "征求意见", "印发", "国务院", "证监会",
        "央行", "发改委", "工信部", "财政部", "监管部门", "规定",
    )),
    ("ma", "企业并购动作", (
        "收购", "并购", "重组", "要约", "借壳", "整合", "股权受让", "竞得",
    )),
    ("hr", "高管人事变动", (
        "辞职", "辞任", "聘任", "任命", "离职", "高管", "董事长", "总经理",
        "监事", "接任", "人事变动", "聘请",
    )),
    ("market", "市场数据与趋势", (
        "融资余额", "融券", "涨停", "跌停", "创新高", "创新低", "成交额",
        "成交量", "资金流", "收益率", "板块", "上涨", "下跌", "收涨", "收跌",
    )),
    ("coop", "企业战略合作", (
        "战略合作", "签署合作", "合作协议", "签约", "联手", "共建", "合资", "达成合作",
    )),
    ("product", "产品发布与迭代", (
        "发布", "上线", "推出", "新品", "迭代", "首发", "量产", "投产",
        "中标", "订单", "获批", "获准",
    )),
    ("tech", "技术突破与创新", (
        "突破", "研发", "专利", "技术创新", "攻克", "芯片", "算法",
        "大模型", "人工智能", "实验室", "AI",
    )),
    ("financing", "企业融资动态", (
        "定增", "增发", "配股", "募资", "可转债", "发债", "发行债券",
        "向特定对象发行", "融资", "回购",
    )),
    ("sector", "细分赛道动态", (
        "赛道", "产业链", "扩产", "产能", "景气", "供需", "涨价", "提价",
        "降价", "竞争", "需求", "供给",
    )),
)

CATEGORY_LABELS: dict[str, str] = {key: label for key, label, _kw in NEWS_CATEGORIES}


def _news_company_key(title: str) -> str:
    """提取新闻标题中的主体（公司/主题），用于采样去重，避免同主体刷屏。"""
    text = str(title or "").strip()
    for sep in ("：", ":", "｜", "|", "—"):
        index = text.find(sep)
        if index > 0:
            return text[:index].strip()
    return text


def _classify_news_title(title: str) -> str | None:
    """按 NEWS_CATEGORIES 优先级对真实标题归类；都不命中返回 None。"""
    text = str(title or "")
    for key, _label, keywords in NEWS_CATEGORIES:
        if any(keyword in text for keyword in keywords):
            return key
    return None


class AnnotationService:
    def __init__(
        self,
        repository: AnnotationRepository,
        calendar_repository: CalendarRepository | None = None,
        news_repository: NewsIndexRepository | None = None,
        summary_repository: SummaryRepository | None = None,
    ) -> None:
        self._repo = repository
        self._calendar = calendar_repository
        self._news = news_repository
        self._summaries = summary_repository

    # ------------------------------------------------------------------ 规范
    @staticmethod
    def spec() -> dict[str, Any]:
        def options(enum_cls, label_key: str) -> list[dict[str, str]]:
            return [
                {"value": item.value, "label": LABELS[label_key].get(item.value, item.value)}
                for item in enum_cls
            ]

        return {
            "spec_version": SPEC_VERSION,
            "event_types": options(EventType, "event_type"),
            "sentiments": options(Sentiment, "sentiment"),
            "macro_meanings": options(MacroMeaning, "macro_meaning"),
            "asset_classes": options(AssetClass, "asset_class"),
            "directions": options(Direction, "direction"),
            "confidences": options(Confidence, "confidence"),
            "statuses": options(AnnotationStatus, "status"),
            "horizons": options(Horizon, "horizon"),
            "importances": options(Importance, "importance"),
            "score_min": SCORE_MIN,
            "score_max": SCORE_MAX,
            "score_meaning": {
                str(k): v for k, v in {
                    -2: "显著负面（强确定性利空该资产）",
                    -1: "偏负面（倾向利空）",
                    0: "中性或影响微弱",
                    1: "偏正面（倾向利好）",
                    2: "显著正面（强确定性利好该资产）",
                }.items()
            },
            "horizon_definition": {
                "short": "公布后 1 个交易日至 2 周内主导资产价格反应",
                "medium": "1 至 3 个月内的宏观叙事与仓位调整",
                "long": "3 个月以上，改变中期趋势或政策路径",
            },
            "importance_definition": {
                "low": "常规数据，影响局限于单一资产或幅度低于历史中位数",
                "medium": "主流关注数据，影响多个资产类别",
                "high": "系统重要性事件，可能改变宏观主线或触发跨资产同步调整",
            },
            "trainable_statuses": [s.value for s in TRAINABLE_STATUSES],
            "annotator_roles": list(ANNOTATOR_ROLES),
            "reviewer_roles": list(REVIEWER_ROLES),
            "review_actions": list(REVIEW_ACTIONS),
            "annotate_actions": list(ANNOTATE_ACTIONS),
            "model_targets": [
                {"name": c["name"], "label": c["label"], "kind": c["kind"], "baseline": c["baseline"]}
                for c in MODEL_TARGETS
            ],
            "indicator_polarity": {
                "reverse_patterns": list(REVERSE_INDICATORS),
                "note": "命中这些模式的指标为反向指标：数值上升代表增长/就业承压，规则建议会换算极性",
            },
            "confidence_source": CONFIDENCE_SOURCE,
        }

    # ------------------------------------------------------------------ 校验
    def _validate_label(self, label: dict[str, Any]) -> None:
        et = label.get("event_type")
        if et and et not in {e.value for e in EventType}:
            raise ApiError(400, "ANNOTATION_INVALID_FIELD", f"非法事件类型：{et}")
        sentiment = label.get("sentiment")
        if sentiment and sentiment not in {s.value for s in Sentiment}:
            raise ApiError(400, "ANNOTATION_INVALID_FIELD", f"非法利好利空判断：{sentiment}")

        meanings = label.get("macro_meaning") or []
        if not isinstance(meanings, list):
            raise ApiError(400, "ANNOTATION_INVALID_FIELD", "macro_meaning 必须是数组")
        valid_meanings = {m.value for m in MacroMeaning}
        for m in meanings:
            if m not in valid_meanings:
                raise ApiError(400, "ANNOTATION_INVALID_FIELD", f"非法宏观含义：{m}")
        if len(set(meanings)) != len(meanings):
            raise ApiError(400, "ANNOTATION_INVALID_FIELD", "宏观含义存在重复项")

        directions = label.get("asset_directions") or {}
        valid_assets = {a.value for a in AssetClass}
        valid_dirs = {d.value for d in Direction}
        for asset, ad in directions.items():
            if asset not in valid_assets:
                raise ApiError(400, "ANNOTATION_INVALID_FIELD", f"非法资产类别：{asset}")
            entry = ad or {}
            direction = entry.get("direction")
            if direction and direction not in valid_dirs:
                raise ApiError(400, "ANNOTATION_INVALID_FIELD", f"非法方向：{direction}")
            score = entry.get("score")
            if score is not None:
                try:
                    score_int = int(score)
                except (TypeError, ValueError):
                    raise ApiError(400, "ANNOTATION_INVALID_FIELD", f"评分必须为整数：{score}")
                if not is_valid_score(score_int):
                    raise ApiError(
                        400, "ANNOTATION_INVALID_FIELD",
                        f"评分 {score} 超出 [{SCORE_MIN}, {SCORE_MAX}] 范围",
                    )
                if direction is None:
                    raise ApiError(400, "ANNOTATION_INVALID_FIELD", "填写评分前必须先给出方向")
                if direction in ("mixed", "uncertain"):
                    raise ApiError(
                        400, "ANNOTATION_SCORE_NOT_ALLOWED",
                        "方向为混合或不确定时不允许填写精确评分，请留空",
                    )

        confidence = label.get("confidence")
        if confidence and confidence not in {c.value for c in Confidence}:
            raise ApiError(400, "ANNOTATION_INVALID_FIELD", f"非法置信度：{confidence}")

        horizon = label.get("horizon")
        if horizon and horizon not in {h.value for h in Horizon}:
            raise ApiError(400, "ANNOTATION_INVALID_FIELD", f"非法影响期限：{horizon}")

        importance = label.get("importance")
        if importance and importance not in {i.value for i in Importance}:
            raise ApiError(400, "ANNOTATION_INVALID_FIELD", f"非法重要性：{importance}")

        for field in ("release_at", "event_at", "ingested_at"):
            value = label.get(field)
            if value and normalize_timestamp(value) is None:
                raise ApiError(
                    400, "ANNOTATION_INVALID_TIMESTAMP",
                    f"{field} 必须是 YYYY-MM-DD 或 YYYY-MM-DDTHH:MM:SS 格式，且日期合法",
                )

    @staticmethod
    def _validate_rationale(label: dict[str, Any]) -> None:
        """提交/确认时必须有人工判断依据，且不能只写“模型认为”。"""
        rationale = (label.get("rationale") or "").strip()
        if not rationale:
            raise ApiError(400, "ANNOTATION_RATIONALE_REQUIRED", "提交或确认前必须填写人工判断依据")
        if len(rationale) < 5:
            raise ApiError(400, "ANNOTATION_RATIONALE_TOO_SHORT", "判断依据过短，请说明事件事实、利好利空判断及传导逻辑")
        lowered = rationale.lower()
        banned = ("模型认为", "模型建议", "ai认为", "llm认为", "模型判定")
        if any(word in lowered for word in banned) and len(rationale) < 20:
            raise ApiError(
                400, "ANNOTATION_RATIONALE_REQUIRED",
                "判断依据不能只引用模型结论，请补充事件事实、利好利空判断及传导逻辑",
            )

    # ------------------------------------------------------------------ 事件定位
    @staticmethod
    def _document_event(source_type: str, row: dict[str, Any]) -> dict[str, Any]:
        """把新闻/资金流研报映射为可标注原文，标题与正文均来自原始数据库。"""
        if source_type == "news":
            source_id = str(row["id"])
            source = row.get("source")
        else:
            source_id = str(row["name"])
            source = row.get("institution")
        title = str(row.get("title") or "")
        content = str(row.get("content") or "")
        event_date = str(row.get("date") or "")
        return {
            "event_id": f"{source_type}:{source_id}",
            "occur_date": event_date,
            "occur_time": "",
            "occur_datetime": event_date,
            "indicator_name": title,
            "home_country": 0,
            "indicator_former": None,
            "indicator_forecast": None,
            "indicator_fact": None,
            "former_raw": None,
            "forecast_raw": None,
            "fact_raw": content,
            "source_type": source_type,
            "source": source,
            "raw_title": title,
            "raw_content": content,
            "topics": row.get("topics") or [],
        }

    def _find_event(self, event_id: str) -> dict[str, Any] | None:
        try:
            if event_id.startswith("news:"):
                if self._news is None:
                    return None
                row = self._news.get_news(event_id.removeprefix("news:"))
                return self._document_event("news", row) if row else None
            if event_id.startswith("summary:"):
                name = event_id.removeprefix("summary:")
                row = self._summaries.get_summary(name) if self._summaries is not None else None
                if row is None:
                    item = CapitalFlowRepository.instance().get(name)
                    row = item.to_dict() if item else None
                return self._document_event("summary", row) if row else None
            if self._calendar:
                return self._calendar.get_event(event_id)
        except Exception:
            # 数据源尚未初始化时不应阻断标注工作台
            return None
        return None

    def _document_rows(
        self,
        source_type: str,
        *,
        start: str | None,
        end: str | None,
        keyword: str | None,
    ) -> list[dict[str, Any]]:
        try:
            if source_type == "summary" and self._summaries is not None:
                _, total = self._summaries.list_summaries(
                    keyword, [], None, None, start, end, 1, 1,
                )
                rows, _ = self._summaries.list_summaries(
                    keyword, [], None, None, start, end, 1, max(total, 1),
                )
                if total == 0:
                    items, _ = CapitalFlowRepository.instance().list(
                        keyword=keyword, start_date=start, end_date=end,
                        page=1, page_size=MAX_EXPORT_ROWS,
                    )
                    rows = [item.to_dict() for item in items]
            else:
                return []
        except Exception:
            return []
        return [self._document_event(source_type, row) for row in rows]

    def _all_events(self, **kwargs) -> list[dict[str, Any]]:
        if not self._calendar:
            return []
        try:
            return self._calendar.query_events(
                kwargs.get("start"), kwargs.get("end"), kwargs.get("country"),
                kwargs.get("indicator"), limit=kwargs.get("limit", 5000), offset=0,
            )
        except Exception:
            return []

    def _annotation_map(self) -> dict[str, dict[str, Any]]:
        annotations = self._repo.list_all_annotations(limit=MAX_EXPORT_ROWS)
        return {a["event_id"]: a for a in annotations}

    @staticmethod
    def _with_annotation(row: dict[str, Any], ann: dict[str, Any] | None) -> dict[str, Any]:
        return {
            **row,
            "annotation_status": ann["status"] if ann else "draft",
            "event_type": ann.get("event_type") if ann else None,
            "importance": ann.get("importance") if ann else None,
            "horizon": ann.get("horizon") if ann else None,
            "assignee": ann.get("assignee") if ann else None,
            "reviewer": ann.get("reviewer") if ann else None,
            "version": ann.get("version") if ann else None,
            "has_label": ann is not None,
            "period": ann.get("period") if ann else None,
        }

    def _page_news_events(
        self,
        ann_map: dict[str, dict[str, Any]],
        *,
        has_label: bool | None,
        start: str | None,
        end: str | None,
        keyword: str | None,
        limit: int,
        offset: int,
    ) -> dict[str, Any]:
        """新闻列表走 SQL 分页，避免每次请求对 90 万条记录全表扫描。"""
        if self._news is None:
            return {"items": [], "total": 0, "limit": limit, "offset": offset}
        if has_label is not False:
            page = offset // limit + 1
            rows, total = self._news.list_news(keyword, start, end, [], None, None, page, limit)
            items = [
                self._with_annotation(
                    self._document_event("news", row), ann_map.get(f"news:{row['id']}")
                )
                for row in rows
            ]
            return {"items": items, "total": total, "limit": limit, "offset": offset}
        # 未标注筛选：SQL 分页后剔除少量已标注行（已标注数量很小）
        annotated_ids = {eid.removeprefix("news:") for eid in ann_map if eid.startswith("news:")}
        collected: list[dict[str, Any]] = []
        total = 0
        page = offset // limit + 1
        for _ in range(20):
            rows, total = self._news.list_news(keyword, start, end, [], None, None, page, limit)
            if not rows:
                break
            for row in rows:
                if row["id"] in annotated_ids:
                    continue
                collected.append(self._with_annotation(self._document_event("news", row), None))
                if len(collected) >= limit:
                    break
            if len(collected) >= limit or page * limit >= total:
                break
            page += 1
        return {"items": collected, "total": total, "limit": limit, "offset": offset}

    def _news_by_annotation(
        self,
        ann_map: dict[str, dict[str, Any]],
        *,
        start: str | None,
        end: str | None,
        keyword: str | None,
        status: str | None,
        event_type: str | None,
        importance: str | None,
        assignee: str | None,
    ) -> list[dict[str, Any]]:
        """按标注筛选时从标注表反查，只取命中的少量新闻，不做全表扫描。"""
        matched: list[tuple[str, dict[str, Any]]] = []
        for event_id, ann in ann_map.items():
            if not event_id.startswith("news:"):
                continue
            if status and ann["status"] != status:
                continue
            if event_type and ann.get("event_type") != event_type:
                continue
            if importance and ann.get("importance") != importance:
                continue
            if assignee and ann.get("assignee") != assignee:
                continue
            matched.append((event_id.removeprefix("news:"), ann))
        items: list[dict[str, Any]] = []
        for news_id, ann in matched:
            row = self._news.get_news(news_id) if self._news else None
            if not row:
                continue
            row_date = str(row.get("date") or "")
            if start and row_date < start:
                continue
            if end and row_date > end:
                continue
            if keyword:
                lowered = keyword.lower()
                title = str(row.get("title") or "").lower()
                source = str(row.get("source") or "").lower()
                if lowered not in title and lowered not in source:
                    continue
            items.append(self._with_annotation(self._document_event("news", row), ann))
        return items

    # ---------------------------------------------------------------- 精选资讯采样
    def _generate_news_sample(self) -> list[dict[str, Any]]:
        """从真实新闻库生成类型均衡的精选候选集（每类 N 条、穿插排布）。

        - 分类按 NEWS_CATEGORIES 顺序先命中先归类，避免"融资余额"误入融资类；
        - 同一主体只出现一次，已有人工标注的新闻不进入精选；
        - 结果写入 annotation_news_sample，保证刷新后顺序稳定。
        """
        if self._news is None:
            return []
        ann_map = self._annotation_map()
        used_companies: set[str] = set()
        used_event_ids: set[str] = set()
        buckets: list[list[dict[str, Any]]] = []
        for key, _label, keywords in NEWS_CATEGORIES:
            # 融资类召回常被“融资余额/融券”等行情类标题刷屏，SQL 层直接排除
            excludes = ["融资余额", "融券"] if key == "financing" else None
            pool = self._news.sample_candidates(
                list(keywords), limit=500, exclude_keywords=excludes,
            )
            picked: list[dict[str, Any]] = []
            for row in pool:
                # 关键词召回的行必须按优先级复核归类，防止“融资余额”被融资类吞并
                if _classify_news_title(row["title"]) != key:
                    continue
                event_id = f"news:{row['id']}"
                if event_id in used_event_ids or event_id in ann_map:
                    continue
                company = _news_company_key(row["title"])
                if company in used_companies:
                    continue
                used_companies.add(company)
                used_event_ids.add(event_id)
                picked.append({
                    "event_id": event_id,
                    "category": key,
                    "title": row["title"],
                    "trade_date": row.get("date"),
                })
                if len(picked) >= NEWS_SAMPLE_PER_CATEGORY:
                    break
            buckets.append(picked)
        sample: list[dict[str, Any]] = []
        for index in range(NEWS_SAMPLE_PER_CATEGORY):
            for bucket in buckets:
                if index < len(bucket):
                    sample.append(bucket[index])
        self._repo.replace_news_sample(sample)
        return sample

    def refresh_news_sample(self) -> dict[str, Any]:
        """清空并重新生成精选集，返回总数与类型分布。"""
        sample = self._generate_news_sample()
        distribution: dict[str, int] = {}
        for row in sample:
            label = CATEGORY_LABELS.get(row["category"], row["category"])
            distribution[label] = distribution.get(label, 0) + 1
        return {"total": len(sample), "distribution": distribution}

    def _curated_news_events(
        self,
        *,
        start: str | None,
        end: str | None,
        status: str | None,
        keyword: str | None,
        has_label: bool | None,
        limit: int,
        offset: int,
    ) -> dict[str, Any]:
        rows = self._repo.get_news_sample()
        if not rows:
            rows = self._generate_news_sample()
        ann_map = self._annotation_map()
        items: list[dict[str, Any]] = []
        for row in rows:
            event_id = row["event_id"]
            ann = ann_map.get(event_id)
            if has_label is True and ann is None:
                continue
            if has_label is False and ann is not None:
                continue
            effective_status = ann["status"] if ann else "draft"
            if status and effective_status != status:
                continue
            if keyword and keyword.lower() not in str(row["title"]).lower():
                continue
            trade_date = str(row.get("trade_date") or "")
            if start and trade_date < start:
                continue
            if end and trade_date > end:
                continue
            document = self._document_event("news", {
                "id": event_id.removeprefix("news:"),
                "date": trade_date,
                "title": row["title"],
                "source": None,
                "content": None,
                "topics": [],
            })
            items.append({
                **self._with_annotation(document, ann),
                "category": row["category"],
                "category_label": CATEGORY_LABELS.get(row["category"], row["category"]),
            })
        return {
            "items": items[offset : offset + limit],
            "total": len(items),
            "limit": limit,
            "offset": offset,
        }

    def _list_document_events(
        self,
        source_type: str,
        *,
        start: str | None,
        end: str | None,
        event_type: str | None,
        status: str | None,
        keyword: str | None,
        importance: str | None,
        assignee: str | None,
        has_label: bool | None,
        limit: int,
        offset: int,
    ) -> dict[str, Any]:
        ann_map = self._annotation_map()
        if source_type == "news":
            annotation_driven = bool(status or event_type or importance or assignee or has_label is True)
            if annotation_driven:
                items = self._news_by_annotation(
                    ann_map, start=start, end=end, keyword=keyword, status=status,
                    event_type=event_type, importance=importance, assignee=assignee,
                )
                return {
                    "items": items[offset : offset + limit],
                    "total": len(items),
                    "limit": limit,
                    "offset": offset,
                }
            return self._page_news_events(
                ann_map, has_label=has_label, start=start, end=end,
                keyword=keyword, limit=limit, offset=offset,
            )
        # 资金流研报总量约千级，全量扫描代价可接受
        rows = self._document_rows("summary", start=start, end=end, keyword=keyword)
        items: list[dict[str, Any]] = []
        for row in rows:
            ann = ann_map.get(row["event_id"])
            if has_label is True and ann is None:
                continue
            if has_label is False and ann is not None:
                continue
            effective_status = ann["status"] if ann else "draft"
            if status and effective_status != status:
                continue
            if event_type and (ann is None or ann.get("event_type") != event_type):
                continue
            if importance and (ann is None or ann.get("importance") != importance):
                continue
            if assignee and (ann is None or ann.get("assignee") != assignee):
                continue
            items.append(self._with_annotation(row, ann))
        return {
            "items": items[offset : offset + limit],
            "total": len(items),
            "limit": limit,
            "offset": offset,
        }

    # ------------------------------------------------------------------ 事件列表
    def list_events(
        self,
        *,
        start: str | None = None,
        end: str | None = None,
        event_type: str | None = None,
        status: str | None = None,
        keyword: str | None = None,
        importance: str | None = None,
        assignee: str | None = None,
        has_label: bool | None = None,
        country: int | None = None,
        source_type: str = "calendar",
        curated: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        """合并经济日历事件与标注状态的列表。

        口径说明：
        - ``status=draft`` 同时包含“已建草稿”和“尚无任何标注记录”的事件；
        - ``has_label=True`` 只返回已有标注记录的事件，``False`` 只返回未标注事件；
        - ``total`` 为当前筛选条件下的全量条数，``items`` 为分页结果。
        """
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        if status and status not in {s.value for s in AnnotationStatus}:
            raise ApiError(400, "ANNOTATION_INVALID_FIELD", f"非法标注状态：{status}")
        if event_type and event_type not in {e.value for e in EventType}:
            raise ApiError(400, "ANNOTATION_INVALID_FIELD", f"非法事件类型：{event_type}")
        if importance and importance not in {i.value for i in Importance}:
            raise ApiError(400, "ANNOTATION_INVALID_FIELD", f"非法重要性：{importance}")
        if source_type not in {"calendar", "news", "summary"}:
            raise ApiError(400, "ANNOTATION_INVALID_FIELD", f"非法原文类型：{source_type}")
        if source_type == "news" and curated:
            return self._curated_news_events(
                start=start, end=end, status=status, keyword=keyword,
                has_label=has_label, limit=limit, offset=offset,
            )
        if source_type != "calendar":
            return self._list_document_events(
                source_type, start=start, end=end, event_type=event_type, status=status,
                keyword=keyword, importance=importance, assignee=assignee,
                has_label=has_label, limit=limit, offset=offset,
            )

        if self._calendar is None:
            annotations, total = self._repo.list_annotations(
                status=status, event_type=event_type, importance=importance,
                assignee=assignee, limit=limit, offset=offset,
            )
            items = [
                {
                    "event_id": a["event_id"],
                    "occur_date": (a.get("release_at") or "")[:10],
                    "occur_time": "",
                    "occur_datetime": a.get("release_at") or "",
                    "indicator_name": a["event_id"],
                    "home_country": 0,
                    "indicator_former": None,
                    "indicator_forecast": None,
                    "indicator_fact": None,
                    "annotation_status": a["status"],
                    "event_type": a.get("event_type"),
                    "importance": a.get("importance"),
                    "horizon": a.get("horizon"),
                    "assignee": a.get("assignee"),
                    "reviewer": a.get("reviewer"),
                    "version": a.get("version"),
                    "has_label": True,
                    "period": a.get("period"),
                }
                for a in annotations
            ]
            return {"items": items, "total": total, "limit": limit, "offset": offset}

        ann_map = self._annotation_map()
        rows = self._all_events(start=start, end=end, country=country)

        items: list[dict[str, Any]] = []
        for row in rows:
            event_id = row["event_id"]
            ann = ann_map.get(event_id)
            if has_label is True and ann is None:
                continue
            if has_label is False and ann is not None:
                continue
            effective_status = ann["status"] if ann else "draft"
            if status and effective_status != status:
                continue
            if event_type and (ann is None or ann.get("event_type") != event_type):
                continue
            if importance and (ann is None or ann.get("importance") != importance):
                continue
            if assignee and (ann is None or ann.get("assignee") != assignee):
                continue
            if keyword:
                lowered = keyword.lower()
                haystack = f"{row.get('indicator_name') or ''} {row.get('fact_raw') or ''}".lower()
                if lowered not in haystack:
                    continue
            items.append({
                **row,
                "annotation_status": effective_status,
                "event_type": ann.get("event_type") if ann else None,
                "importance": ann.get("importance") if ann else None,
                "horizon": ann.get("horizon") if ann else None,
                "assignee": ann.get("assignee") if ann else None,
                "reviewer": ann.get("reviewer") if ann else None,
                "version": ann.get("version") if ann else None,
                "has_label": ann is not None,
                "period": (ann.get("period") if ann else None) or extract_period(row.get("indicator_name") or ""),
            })

        total = len(items)
        items = items[offset : offset + limit]
        return {"items": items, "total": total, "limit": limit, "offset": offset}

    # ------------------------------------------------------------------ 事件详情
    def get_event_detail(self, event_id: str) -> dict[str, Any]:
        event = self._find_event(event_id)
        ann = self._repo.get_annotation(event_id)
        if event is None and ann is None:
            raise ApiError(404, "ANNOTATION_EVENT_NOT_FOUND", f"事件不存在：{event_id}")

        peers = self._repo.list_peers(event_id)
        history = self._repo.list_history(event_id)
        predictions = self._repo.get_predictions(event_id)

        # 事件时间口径：源数据没有的字段保持为空，不伪造
        release_at = normalize_timestamp(event.get("occur_datetime")) if event else None
        event_view = None
        if event:
            event_view = {
                **event,
                "period": extract_period(event.get("indicator_name") or "") if event.get("source_type") in (None, "calendar") else None,
                "release_at": release_at,
                "event_at": None,
                "ingested_at": ann.get("ingested_at") if ann else None,
                "unit": _infer_unit(event) if event.get("source_type") in (None, "calendar") else None,
            }

        agreement = self.agreement_for_event(event_id, ann, peers)
        return {
            "event": event_view,
            "annotation": ann,
            "peers": peers,
            "predictions": predictions,
            "history": history,
            "agreement": agreement,
            "allowed_actions": (
                [a for (src, a), _ in ALLOWED_TRANSITIONS.items() if src == AnnotationStatus(ann["status"])]
                if ann else ["save", "submit"]
            ),
            "next_statuses": (
                [s.value for s in allowed_next_statuses(AnnotationStatus(ann["status"]))]
                if ann else ["draft", "submitted"]
            ),
        }

    # ------------------------------------------------------------------ 建议
    def suggest(self, event_id: str) -> dict[str, Any]:
        """生成规则建议并保存为候选预测（仅建议，不动人工标签）。"""
        event = self._find_event(event_id)
        if event is None:
            raise ApiError(404, "ANNOTATION_EVENT_NOT_FOUND", f"事件不存在：{event_id}")
        suggestion = rule_suggest(event)
        self._repo.upsert_prediction(
            event_id=event_id,
            model_version="rule-v1",
            source=suggestion["source"],
            event_type=suggestion["event_type"],
            macro_meaning=suggestion["macro_meaning"],
            asset_directions=suggestion["asset_directions"],
            confidence=suggestion["confidence"],
            rationale=suggestion["rationale"],
            evidence=suggestion.get("evidence"),
        )
        return suggestion

    def predict_with_model(self, event_id: str, *, model_version: str | None = None) -> dict[str, Any]:
        """用已启用的训练模型生成候选建议（仅建议，不写人工标签）。"""
        event = self._find_event(event_id)
        if event is None:
            raise ApiError(404, "ANNOTATION_EVENT_NOT_FOUND", f"事件不存在：{event_id}")
        version = model_version
        if version is None:
            active = self._repo.get_active_model_run()
            if active is None:
                raise ApiError(404, "ANNOTATION_MODEL_NOT_FOUND", "当前没有已启用的模型，请先训练并启用")
            version = active["model_version"]
        artifact = self._repo.get_artifact(version)
        if artifact is None:
            raise ApiError(404, "ANNOTATION_MODEL_NOT_FOUND", f"模型产物不存在：{version}")

        result = predict_with_artifact(artifact, event)
        targets = result.get("targets") or {}
        directions: dict[str, dict[str, Any]] = {}
        for asset in COMPARE_ASSETS:
            entry = targets.get(f"direction:{asset}")
            if entry:
                directions[asset] = {"direction": entry["prediction"], "score": None}
        meaning_entry = targets.get("macro_meaning") or {}
        confidence_entry = targets.get("direction:equity") or next(iter(targets.values()), {})
        rationale = "；".join(
            f"{MODEL_LABELS.get(name, name)}={entry.get('prediction')}"
            for name, entry in targets.items()
            if entry.get("prediction") not in (None, []) and name in MODEL_LABELS
        )
        self._repo.upsert_prediction(
            event_id=event_id,
            model_version=version,
            source="model",
            event_type=(targets.get("event_type") or {}).get("prediction"),
            macro_meaning=meaning_entry.get("prediction") or [],
            asset_directions=directions,
            confidence=confidence_entry.get("confidence"),
            rationale=rationale or None,
            evidence={
                "confidence_source": result.get("confidence_source"),
                "targets": targets,
            },
        )
        return {
            "model_version": version,
            "confidence_source": result.get("confidence_source"),
            "targets": targets,
        }

    # ------------------------------------------------------------------ 领取 / 分配
    def claim(self, event_id: str, *, actor: str, allow_takeover: bool = False) -> dict[str, Any]:
        if self._find_event(event_id) is None and self._repo.get_annotation(event_id) is None:
            raise ApiError(404, "ANNOTATION_EVENT_NOT_FOUND", f"事件不存在：{event_id}")
        try:
            return self._repo.try_claim(
                event_id, actor, spec_version=SPEC_VERSION, allow_takeover=allow_takeover,
            )
        except ValueError as exc:
            raise ApiError(409, "ANNOTATION_ALREADY_CLAIMED", str(exc)) from exc

    def release_claim(self, event_id: str, *, actor: str, note: str | None = None) -> dict[str, Any]:
        ann = self._repo.get_annotation(event_id)
        if ann is None:
            raise ApiError(404, "ANNOTATION_EVENT_NOT_FOUND", f"事件尚未领取：{event_id}")
        if ann.get("assignee") and ann["assignee"] != actor:
            raise ApiError(403, "ANNOTATION_NOT_ASSIGNEE", f"该事件由 {ann['assignee']} 领取，无权释放")
        try:
            return self._repo.release_claim(event_id, actor, note=note)
        except ValueError as exc:
            raise ApiError(404, "ANNOTATION_EVENT_NOT_FOUND", str(exc)) from exc

    def list_assignments(self, *, assignee: str | None = None, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        annotations, total = self._repo.list_annotations(assignee=assignee, limit=limit, offset=offset)
        return {"items": annotations, "total": total, "limit": limit, "offset": offset}

    # ------------------------------------------------------------------ 双人标注
    def submit_peer(self, event_id: str, *, annotator: str, label: dict[str, Any]) -> dict[str, Any]:
        """第二标注者独立提交，不改变主标注状态，仅用于分歧比对。"""
        if self._find_event(event_id) is None:
            raise ApiError(404, "ANNOTATION_EVENT_NOT_FOUND", f"事件不存在：{event_id}")
        self._validate_label(label)
        primary = self._repo.get_annotation(event_id)
        if primary and primary.get("annotator") == annotator:
            raise ApiError(
                400, "ANNOTATION_PEER_SAME_ANNOTATOR",
                "主标注者不能同时作为第二标注者，请由另一名分析师独立标注",
            )
        return self._repo.upsert_peer(event_id=event_id, annotator=annotator, data=label)

    # ------------------------------------------------------------------ 保存 / 流转
    def save_annotation(
        self,
        *,
        event_id: str,
        label: dict[str, Any],
        actor: str,
        action: str,
        expected_version: int | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        self._validate_label(label)
        current = self._repo.get_annotation(event_id)
        current_status = AnnotationStatus(current["status"]) if current else AnnotationStatus.DRAFT

        target_status = ALLOWED_TRANSITIONS.get((current_status, action))
        if target_status is None:
            raise ApiError(
                400, "ANNOTATION_INVALID_TRANSITION",
                f"不允许的状态流转：{current_status.value} --{action}-->",
            )
        if action in ("submit", "confirm", "arbitrate"):
            self._validate_rationale(label)
        if action in ("revise", "reject") and not (note or "").strip():
            raise ApiError(400, "ANNOTATION_NOTE_REQUIRED", "退回或驳回必须填写复核意见")
        if action in REVIEW_ACTIONS and current is None:
            raise ApiError(400, "ANNOTATION_INVALID_TRANSITION", "尚无标注记录，无法执行复核动作")
        if current is not None and action in ANNOTATE_ACTIONS and current.get("assignee") not in (None, actor):
            raise ApiError(
                409, "ANNOTATION_ALREADY_CLAIMED",
                f"该事件由 {current['assignee']} 领取，请先由领取人或管理员调整",
            )

        now = utc_now_iso()
        event = self._find_event(event_id)
        release_at = normalize_timestamp(label.get("release_at")) or (
            normalize_timestamp(event.get("occur_datetime")) if event else None
        )
        data: dict[str, Any] = {
            "status": target_status.value,
            "event_type": label.get("event_type"),
            "sentiment": label.get("sentiment"),
            "macro_meaning": list(label.get("macro_meaning") or []),
            "asset_directions": dict(label.get("asset_directions") or {}),
            "confidence": label.get("confidence"),
            "rationale": label.get("rationale"),
            "horizon": label.get("horizon"),
            "importance": label.get("importance"),
            "period": label.get("period") or (extract_period(event.get("indicator_name") or "") if event else None),
            "release_at": release_at,
            "event_at": normalize_timestamp(label.get("event_at")),
            "ingested_at": (
                normalize_timestamp(label.get("ingested_at"))
                or (current or {}).get("ingested_at")
                or now
            ),
            "event_group": label.get("event_group") or (
                f"{(release_at or '')[:10]}|{event.get('home_country')}|{_norm_name(event.get('indicator_name') or '')}"
                if event else None
            ),
            "spec_version": SPEC_VERSION,
        }
        if action in ANNOTATE_ACTIONS:
            data["annotator"] = actor
            data["annotated_at"] = now
        if action in REVIEW_ACTIONS:
            data["reviewer"] = actor
            data["reviewed_at"] = now

        # 双人分歧信息写入审计备注，保留双方原始标签
        peers = self._repo.list_peers(event_id)
        if peers and action in ("confirm", "arbitrate"):
            conflict = self.agreement_for_event(event_id, {**data, "version": current["version"] if current else 1}, peers)
            note = _compose_arbitration_note(note, conflict)

        try:
            result = self._repo.upsert_annotation(
                event_id=event_id,
                expected_version=expected_version,
                data=data,
                actor=actor,
                action=action,
                note=note,
            )
        except ValueError as exc:
            raise ApiError(409, "ANNOTATION_CONFLICT", str(exc)) from exc
        return result

    # ------------------------------------------------------------------ 一致性
    def agreement_for_event(
        self,
        event_id: str,
        annotation: dict[str, Any] | None,
        peers: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if annotation is None:
            return {"available": False, "reason": "尚无主标注"}
        peers = peers if peers is not None else self._repo.list_peers(event_id)
        if not peers:
            return {"available": False, "reason": "尚无双人标注"}
        peer = peers[0]
        fields: dict[str, Any] = {}
        for field in COMPARE_SINGLE_FIELDS:
            fields[field] = {
                "primary": annotation.get(field),
                "peer": peer.get(field),
                "agree": annotation.get(field) == peer.get(field),
            }
        for asset in COMPARE_ASSETS:
            a = ((annotation.get("asset_directions") or {}).get(asset) or {}).get("direction")
            b = ((peer.get("asset_directions") or {}).get(asset) or {}).get("direction")
            fields[f"direction:{asset}"] = {"primary": a, "peer": b, "agree": a == b}
        a_meaning = set(annotation.get("macro_meaning") or [])
        b_meaning = set(peer.get("macro_meaning") or [])
        union = a_meaning | b_meaning
        fields["macro_meaning"] = {
            "primary": sorted(a_meaning),
            "peer": sorted(b_meaning),
            "agree": a_meaning == b_meaning,
            "jaccard": (len(a_meaning & b_meaning) / len(union)) if union else 1.0,
        }
        disagree = [name for name, item in fields.items() if not item["agree"]]
        return {
            "available": True,
            "peer_annotator": peer.get("annotator"),
            "fields": fields,
            "disagreements": disagree,
            "has_conflict": bool(disagree),
        }

    def agreement(self) -> dict[str, Any]:
        """标注者间一致性：原始一致率 + Cohen's kappa（单标签字段）。"""
        annotations = {
            a["event_id"]: a
            for a in self._repo.list_all_annotations(limit=MAX_EXPORT_ROWS)
            if a["status"] in ("submitted", "confirmed")
        }
        peers = self._repo.list_all_peers(limit=MAX_EXPORT_ROWS)
        pair_counts: dict[str, list[tuple[Any, Any]]] = defaultdict(list)
        events: set[str] = set()
        for peer in peers:
            primary = annotations.get(peer["event_id"])
            if primary is None:
                continue
            events.add(peer["event_id"])
            for field in COMPARE_SINGLE_FIELDS:
                pair_counts[field].append((primary.get(field), peer.get(field)))
            for asset in COMPARE_ASSETS:
                pair_counts[f"direction:{asset}"].append((
                    ((primary.get("asset_directions") or {}).get(asset) or {}).get("direction"),
                    ((peer.get("asset_directions") or {}).get(asset) or {}).get("direction"),
                ))
            pair_counts["macro_meaning"].append((
                tuple(sorted(primary.get("macro_meaning") or [])),
                tuple(sorted(peer.get("macro_meaning") or [])),
            ))

        fields: dict[str, Any] = {}
        for field, pairs in pair_counts.items():
            scored = [(a, b) for a, b in pairs if a not in (None, ()) and b not in (None, ())]
            n = len(scored)
            if n == 0:
                fields[field] = {"sample_count": 0, "observed_agreement": None, "cohen_kappa": None}
                continue
            agree = sum(1 for a, b in scored if a == b)
            fields[field] = {
                "sample_count": n,
                "observed_agreement": agree / n,
                "cohen_kappa": _cohen_kappa([a for a, _ in scored], [b for _, b in scored]),
            }
        return {
            "pair_count": len(events),
            "fields": fields,
            "note": "样本量低于 30 对时，一致性指标波动较大，应结合具体样本复查。",
        }

    # ------------------------------------------------------------------ 统计
    def stats(self) -> dict[str, Any]:
        annotations = self._repo.list_all_annotations(limit=MAX_EXPORT_ROWS)
        peers = self._repo.list_all_peers(limit=MAX_EXPORT_ROWS)
        peer_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for peer in peers:
            peer_map[peer["event_id"]].append(peer)

        by_status: Counter[str] = Counter()
        by_event_type: Counter[str] = Counter()
        by_sentiment: Counter[str] = Counter()
        by_horizon: Counter[str] = Counter()
        by_importance: Counter[str] = Counter()
        by_macro_meaning: Counter[str] = Counter()
        by_direction: dict[str, Counter[str]] = {asset: Counter() for asset in COMPARE_ASSETS}
        by_annotator: Counter[str] = Counter()

        conflicts = 0
        for ann in annotations:
            by_status[ann["status"]] += 1
            if ann.get("event_type"):
                by_event_type[ann["event_type"]] += 1
            if ann.get("sentiment"):
                by_sentiment[ann["sentiment"]] += 1
            if ann.get("horizon"):
                by_horizon[ann["horizon"]] += 1
            if ann.get("importance"):
                by_importance[ann["importance"]] += 1
            for meaning in ann.get("macro_meaning") or []:
                by_macro_meaning[meaning] += 1
            for asset in COMPARE_ASSETS:
                direction = ((ann.get("asset_directions") or {}).get(asset) or {}).get("direction")
                if direction:
                    by_direction[asset][direction] += 1
            if ann.get("annotator"):
                by_annotator[ann["annotator"]] += 1
            if ann["event_id"] in peer_map:
                result = self.agreement_for_event(ann["event_id"], ann, peer_map[ann["event_id"]])
                if result.get("has_conflict"):
                    conflicts += 1

        total_events = None
        if self._calendar is not None:
            try:
                total_events = self._calendar.count_events()
            except Exception:
                total_events = None
        annotated_ids = {a["event_id"] for a in annotations}
        pending = (
            max(0, total_events - len(annotated_ids)) if total_events is not None
            else by_status.get("draft", 0)
        )

        return {
            "total": len(annotations),
            "by_status": dict(by_status),
            "by_event_type": dict(by_event_type),
            "by_sentiment": dict(by_sentiment),
            "by_horizon": dict(by_horizon),
            "by_importance": dict(by_importance),
            "by_macro_meaning": dict(by_macro_meaning),
            "by_direction": {asset: dict(counter) for asset, counter in by_direction.items()},
            "by_annotator": dict(by_annotator),
            "pending_count": pending,
            "submitted_count": by_status.get("submitted", 0),
            "confirmed_count": by_status.get("confirmed", 0),
            "rejected_count": by_status.get("rejected", 0),
            "disagreement_count": conflicts,
            "peer_annotation_count": len(peers),
            "total_calendar_events": total_events,
            "trainable": by_status.get("confirmed", 0),
        }

    def label_distribution(self, *, only_confirmed: bool = True) -> dict[str, Any]:
        annotations = self._repo.list_all_annotations(limit=MAX_EXPORT_ROWS)
        if only_confirmed:
            annotations = [a for a in annotations if a["status"] == "confirmed"]
        result: dict[str, Any] = {"sample_count": len(annotations), "fields": {}}
        for field in COMPARE_SINGLE_FIELDS:
            counter = Counter(a.get(field) for a in annotations if a.get(field))
            result["fields"][field] = dict(counter)
        for asset in COMPARE_ASSETS:
            counter = Counter(
                ((a.get("asset_directions") or {}).get(asset) or {}).get("direction")
                for a in annotations
            )
            counter.pop(None, None)
            result["fields"][f"direction:{asset}"] = dict(counter)
        counter = Counter()
        for a in annotations:
            counter.update(a.get("macro_meaning") or [])
        result["fields"]["macro_meaning"] = dict(counter)
        return result

    # ------------------------------------------------------------------ 抽检
    def quality_sample(
        self,
        *,
        size: int = 20,
        ratios: str = "low_confidence,conflict,rare_label,high_importance",
        seed: int = 20260101,
    ) -> dict[str, Any]:
        """人工质检抽样：按优先级加权抽取已确认样本。"""
        size = max(1, min(size, 200))
        priorities = [p.strip() for p in ratios.split(",") if p.strip()]
        annotations = [a for a in self._repo.list_all_annotations(limit=MAX_EXPORT_ROWS) if a["status"] == "confirmed"]
        if not annotations:
            return {"items": [], "total": 0, "size": size, "priorities": priorities,
                    "note": "暂无已确认样本可抽检"}

        # 稀有标签：整体已确认样本中出现次数最少的标签
        global_counts: Counter[str] = Counter()
        for ann in annotations:
            if ann.get("event_type"):
                global_counts[ann["event_type"]] += 1
            for meaning in ann.get("macro_meaning") or []:
                global_counts[meaning] += 1
        rarest = {label for label, count in global_counts.items() if count <= 2}

        peer_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for peer in self._repo.list_all_peers(limit=MAX_EXPORT_ROWS):
            peer_map[peer["event_id"]].append(peer)

        scored: list[tuple[float, dict[str, Any]]] = []
        for ann in annotations:
            reasons: list[str] = []
            score = 0.0
            if "low_confidence" in priorities and ann.get("confidence") == "low":
                reasons.append("低置信度")
                score += 3.0
            if "high_importance" in priorities and ann.get("importance") == "high":
                reasons.append("高重要性事件")
                score += 2.0
            if "conflict" in priorities:
                if ann["event_id"] in peer_map:
                    agreement = self.agreement_for_event(ann["event_id"], ann, peer_map[ann["event_id"]])
                    if agreement.get("has_conflict"):
                        reasons.append("双人标注分歧")
                        score += 3.0
                conflict_pred = _rule_conflict(ann)
                if conflict_pred:
                    reasons.append(f"规则/人工冲突（{conflict_pred}）")
                    score += 2.0
                suggestion = _prediction_conflict(ann, self._repo.get_predictions(ann["event_id"]))
                if suggestion:
                    reasons.append(f"建议/人工冲突（{suggestion}）")
                    score += 2.5
            if "rare_label" in priorities:
                hit = {label for label in (ann.get("macro_meaning") or []) if label in rarest}
                if ann.get("event_type") in rarest:
                    hit.add(ann["event_type"])
                if hit:
                    reasons.append("稀有标签：" + "、".join(sorted(hit)))
                    score += 1.5
            if not reasons:
                score = 0.2
                reasons.append("随机抽检")
            scored.append((score, {**ann, "sample_reasons": reasons}))

        scored.sort(key=lambda item: item[0], reverse=True)
        rng = random.Random(seed)
        head = [item for item in scored if item[0] >= 1.0]
        tail = [item for item in scored if item[0] < 1.0]
        chosen = head[:size]
        if len(chosen) < size and tail:
            chosen.extend(rng.sample(tail, min(size - len(chosen), len(tail))))
        return {
            "items": [item for _, item in chosen],
            "total": len(annotations),
            "size": size,
            "priorities": priorities,
            "seed": seed,
            "note": "优先抽检低置信度、双人分歧、规则冲突、稀有标签与高重要性事件。",
        }

    # ------------------------------------------------------------------ 导出
    def export(self, *, fmt: str = "csv", status: str | None = None) -> tuple[str, str, str]:
        """导出人工标注数据，返回 (文件名, 内容, media_type)。"""
        annotations = self._repo.list_all_annotations(limit=MAX_EXPORT_ROWS)
        if status:
            annotations = [a for a in annotations if a["status"] == status]
        rows = [_export_row(a) for a in annotations]
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        if fmt == "json":
            return (
                f"macro-annotations-{stamp}.json",
                json.dumps(rows, ensure_ascii=False, indent=2),
                "application/json",
            )
        buffer = io.StringIO()
        fieldnames = list(rows[0].keys()) if rows else list(_EXPORT_COLUMNS)
        writer = csv.DictWriter(buffer, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
        return (
            f"macro-annotations-{stamp}.csv",
            buffer.getvalue(),
            "text/csv; charset=utf-8",
        )

    # ------------------------------------------------------------------ 训练 / 评估
    def _training_samples(self) -> list[dict[str, Any]]:
        confirmed = self._repo.list_confirmed_annotations()
        events: dict[str, dict[str, Any]] = {}
        if self._calendar is not None:
            for row in self._all_events():
                events[row["event_id"]] = row
        samples: list[dict[str, Any]] = []
        for ann in confirmed:
            event = events.get(ann["event_id"])
            if event is None and ann["event_id"].startswith(("news:", "summary:")):
                event = self._find_event(ann["event_id"])
            event = event or {}
            samples.append({
                **ann,
                "indicator_name": event.get("indicator_name"),
                "indicator_fact": event.get("indicator_fact"),
                "indicator_forecast": event.get("indicator_forecast"),
                "indicator_former": event.get("indicator_former"),
                "fact_raw": event.get("fact_raw"),
                "forecast_raw": event.get("forecast_raw"),
                "former_raw": event.get("former_raw"),
                "home_country": event.get("home_country"),
            })
        return samples

    def train(self, *, actor: str) -> dict[str, Any]:
        """仅使用已确认样本训练；训练不自动覆盖任何已确认标签。"""
        samples = self._training_samples()
        model_version = (
            f"mtl-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f')}"
        )
        result = run_training(samples, spec_version=SPEC_VERSION, feature_version=FEATURE_VERSION)
        artifact = dict(result.pop("artifact") or {})
        artifact["trained_at"] = utc_now_iso()
        run = {
            "model_version": model_version,
            "spec_version": SPEC_VERSION,
            "feature_version": FEATURE_VERSION,
            "created_by": actor,
            **result,
            "is_active": False,  # 训练后默认不生效，需人工显式启用
            "created_at": utc_now_iso(),
        }
        self._repo.save_model_run(run)
        if artifact.get("targets"):
            self._repo.save_artifact(
                model_version=model_version,
                spec_version=SPEC_VERSION,
                feature_version=FEATURE_VERSION,
                payload=artifact,
            )
        run["activated_by"] = None
        run["trained_by"] = actor
        return run

    def list_model_runs(self) -> list[dict[str, Any]]:
        return self._repo.list_model_runs()

    def get_model_run(self, model_version: str) -> dict[str, Any]:
        for run in self._repo.list_model_runs():
            if run["model_version"] == model_version:
                return run
        raise ApiError(404, "ANNOTATION_MODEL_NOT_FOUND", f"模型版本不存在：{model_version}")

    def model_errors(self, model_version: str, *, limit: int = 200) -> dict[str, Any]:
        """模型错误样本复盘：按目标返回测试集中被分错的样本。"""
        run = self.get_model_run(model_version)
        targets = run.get("targets") or {}
        errors: dict[str, Any] = {}
        for name, detail in targets.items():
            samples = (detail or {}).get("error_samples") or []
            if samples:
                errors[name] = {
                    "label": (detail or {}).get("label"),
                    "error_count": len(samples),
                    "samples": samples[:limit],
                }
        return {
            "model_version": model_version,
            "feature_version": run.get("feature_version"),
            "spec_version": run.get("spec_version"),
            "errors": errors,
            "note": "错误样本仅来自测试集；事件数量少于实际错误总数时按上限截断。",
        }

    def compare_models(self, model_version: str, baseline_version: str) -> dict[str, Any]:
        current = self.get_model_run(model_version)
        baseline = self.get_model_run(baseline_version)
        current_targets = current.get("targets") or {}
        baseline_targets = baseline.get("targets") or {}
        comparison = {}
        for name, detail in current_targets.items():
            base = baseline_targets.get(name) or {}
            cur_metric = _primary_metric(detail)
            base_metric = _primary_metric(base)
            comparison[name] = {
                "current": cur_metric,
                "baseline": base_metric,
                "delta": (cur_metric - base_metric) if (cur_metric is not None and base_metric is not None) else None,
                "current_status": (detail or {}).get("status"),
                "baseline_status": (base or {}).get("status"),
            }
        return {
            "model_version": model_version,
            "baseline_version": baseline_version,
            "targets": comparison,
        }

    def activate_model(self, model_version: str, *, actor: str) -> dict[str, Any]:
        """人工显式将某次训练设为当前建议模型（可回滚到任意历史版本）。"""
        run = self.get_model_run(model_version)
        if not (run.get("targets") or {}):
            raise ApiError(400, "ANNOTATION_MODEL_NOT_ACTIVATABLE", "该版本没有任何已训练目标，不能启用")
        self._repo.set_active_model(model_version)
        return {
            "model_version": model_version,
            "is_active": True,
            "activated_by": actor,
            "previous_active": None,
        }

    def get_active_model(self) -> dict[str, Any] | None:
        return self._repo.get_active_model_run()


# ---------------------------------------------------------------------------
# 辅助函数
# ---------------------------------------------------------------------------
MODEL_LABELS = {cfg["name"]: cfg["label"] for cfg in MODEL_TARGETS}


def _norm_name(name: str) -> str:
    return re.sub(r"[\s\d]", "", (name or "").lower()) or "unknown"


def _infer_unit(event: dict[str, Any]) -> str | None:
    for key in ("fact_raw", "forecast_raw", "former_raw"):
        raw = str(event.get(key) or "")
        if "%" in raw or "％" in raw:
            return "%"
        if "万亿" in raw:
            return "万亿"
        if "亿" in raw:
            return "亿"
    return None


def _primary_metric(detail: dict[str, Any] | None) -> float | None:
    if not detail:
        return None
    metrics = detail.get("metrics") or {}
    if metrics.get("accuracy") is not None:
        return metrics["accuracy"]
    micro = metrics.get("micro") or {}
    return micro.get("f1")


def _cohen_kappa(rater_a: Iterable[Any], rater_b: Iterable[Any]) -> float | None:
    """Cohen's kappa；两个评分者边际完全一致导致期望一致率为 1 时返回 None。"""
    pairs = list(zip(rater_a, rater_b))
    n = len(pairs)
    if n == 0:
        return None
    agree = sum(1 for a, b in pairs if a == b) / n
    count_a = Counter(a for a, _ in pairs)
    count_b = Counter(b for _, b in pairs)
    expected = sum((count_a[label] / n) * (count_b[label] / n) for label in set(count_a) | set(count_b))
    if expected >= 1.0:
        return None
    return (agree - expected) / (1 - expected)


def _rule_conflict(annotation: dict[str, Any]) -> str | None:
    """规则建议与人工标签的明显冲突（用于抽检优先级）。"""
    event_type = annotation.get("event_type")
    sentiment = annotation.get("sentiment")
    if event_type == "economic_data" and sentiment is None:
        return "经济数据缺少利好/利空判断"
    if annotation.get("importance") == "high" and not annotation.get("rationale"):
        return "高重要性事件缺少依据"
    directions = annotation.get("asset_directions") or {}
    if directions and all((d or {}).get("direction") in (None, "uncertain") for d in directions.values()):
        return "全部资产方向不确定"
    return None


def _prediction_conflict(annotation: dict[str, Any], predictions: list[dict[str, Any]]) -> str | None:
    """已存建议（规则/模型）与人工标签的冲突，用于抽检优先级。"""
    manual = ((annotation.get("asset_directions") or {}).get("equity") or {}).get("direction")
    if not manual:
        return None
    for prediction in predictions:
        suggested = ((prediction.get("asset_directions") or {}).get("equity") or {}).get("direction")
        if suggested and suggested != manual and suggested not in ("uncertain", "mixed"):
            return f"{prediction.get('model_version')} 权益方向={suggested}，人工={manual}"
        if prediction.get("event_type") and annotation.get("event_type") \
                and prediction["event_type"] != annotation["event_type"]:
            return f"{prediction.get('model_version')} 事件类型建议与人工不一致"
    return None


def _compose_arbitration_note(note: str | None, conflict: dict[str, Any]) -> str:
    base = (note or "").strip()
    if not conflict.get("available"):
        return base or "复核确认"
    parts = [f"双人标注分歧：{'、'.join(conflict.get('disagreements') or [])}"]
    for field in conflict.get("disagreements") or []:
        item = conflict["fields"][field]
        parts.append(f"{field} 主={item.get('primary')} 副={item.get('peer')}")
    return (base + "；" if base else "") + "；".join(parts)


_EXPORT_COLUMNS = (
    "event_id", "status", "annotator", "reviewer", "annotated_at", "reviewed_at",
    "event_type", "sentiment", "macro_meaning", "horizon", "importance", "confidence",
    "equity_direction", "equity_score", "bond_direction", "bond_score",
    "fx_direction", "fx_score", "commodity_direction", "commodity_score",
    "period", "release_at", "event_at", "ingested_at", "rationale",
    "spec_version", "version",
)


def _export_row(annotation: dict[str, Any]) -> dict[str, Any]:
    directions = annotation.get("asset_directions") or {}
    row = {
        "event_id": annotation.get("event_id"),
        "status": annotation.get("status"),
        "annotator": annotation.get("annotator"),
        "reviewer": annotation.get("reviewer"),
        "annotated_at": annotation.get("annotated_at"),
        "reviewed_at": annotation.get("reviewed_at"),
        "event_type": annotation.get("event_type"),
        "sentiment": annotation.get("sentiment"),
        "macro_meaning": "|".join(annotation.get("macro_meaning") or []),
        "horizon": annotation.get("horizon"),
        "importance": annotation.get("importance"),
        "confidence": annotation.get("confidence"),
        "period": annotation.get("period"),
        "release_at": annotation.get("release_at"),
        "event_at": annotation.get("event_at"),
        "ingested_at": annotation.get("ingested_at"),
        "rationale": annotation.get("rationale"),
        "spec_version": annotation.get("spec_version"),
        "version": annotation.get("version"),
    }
    for asset in COMPARE_ASSETS:
        entry = directions.get(asset) or {}
        row[f"{asset}_direction"] = entry.get("direction")
        row[f"{asset}_score"] = entry.get("score")
    return row
