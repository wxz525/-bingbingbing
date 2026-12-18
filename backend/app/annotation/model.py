"""多目标任务模型：TF-IDF + 最近质心（纯 Python，无第三方依赖）。

训练目标（互相独立，各自记录样本量、标签分布、指标与错误样本）：
1. ``event_type``      事件类型（单标签）
2. ``sentiment``       对相关公司/行业的利好利空（单标签）
3. ``macro_meaning``   宏观含义（多标签）
4. ``direction:equity|bond|fx|commodity``  各资产方向（4 个单标签目标）
5. ``intensity``       影响强度（-2~+2 单标签，仅在人工给出评分时可用）
6. ``horizon``         影响期限（单标签 short/medium/long）
7. ``importance``      事件重要性（单标签 low/medium/high）

数据与切分：
- 只接受“已确认”标注（由调用方保证）；
- 按 ``release_at`` 升序、以“事件组”为单位切分，同一事件/重复文本不跨训练集与测试集；
- ``release_at`` 缺失或非法样本不参与训练，单独列入 ``excluded`` 报告。

评估：
- 每个目标输出 accuracy（单标签）、macro P/R/F1、分标签指标、混淆矩阵、样本数；
- 与多数类基线（单标签）或规则基线（event_type / 方向）对比，输出差值；
- 类别样本不足时给出明确 warning，不宣称模型可靠。

置信度来源：最近质心的余弦相似度“第一名与第二名差距”（margin），
不是概率；``confidence_source`` 固定为 ``similarity_margin``。
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

from app.annotation.numeric import (
    compare_values,
    indicator_polarity,
    normalize_timestamp,
    resolve_values,
)
from app.annotation.spec import (
    MIN_PER_CLASS,
    MIN_TARGET_CLASSES,
    MIN_TARGET_SAMPLES,
    MIN_TRAIN_SAMPLES,
    MODEL_TARGETS,
)

FEATURE_VERSION = "tfidf-char-ngram-v2"
CONFIDENCE_SOURCE = "similarity_margin"
MAX_ERROR_SAMPLES = 20

_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]|[A-Za-z0-9]+")


# ---------------------------------------------------------------------------
# 文本特征
# ---------------------------------------------------------------------------
def tokenize(text: str, ngram: int = 2) -> list[str]:
    """中文按字、英文按词，再取字 n-gram（避免中文分词依赖）。"""
    text = (text or "").lower()
    chars = [c for c in text if not c.isspace()]
    tokens: list[str] = []
    if len(chars) >= ngram:
        for i in range(len(chars) - ngram + 1):
            tokens.append("".join(chars[i : i + ngram]))
    else:
        tokens = chars
    return tokens or ["<empty>"]


def build_tfidf(docs: list[list[str]]) -> tuple[list[dict[str, float]], dict[str, float]]:
    df: Counter[str] = Counter()
    for doc in docs:
        for term in set(doc):
            df[term] += 1
    n = max(len(docs), 1)
    idf = {term: math.log((n + 1) / (count + 1)) + 1.0 for term, count in df.items()}
    vectors: list[dict[str, float]] = []
    for doc in docs:
        tf = Counter(doc)
        length = sum(tf.values()) or 1
        vec = {term: (count / length) * idf[term] for term, count in tf.items()}
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        vectors.append({term: v / norm for term, v in vec.items()})
    return vectors, idf


def vectorize(text: str, idf: dict[str, float], ngram: int = 2) -> dict[str, float]:
    tokens = tokenize(text, ngram)
    tf = Counter(tokens)
    length = sum(tf.values()) or 1
    vec = {term: (count / length) * idf.get(term, 0.0) for term, count in tf.items()}
    norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
    return {term: v / norm for term, v in vec.items()}


def cosine(a: dict[str, float], b: dict[str, float]) -> float:
    if not a or not b:
        return 0.0
    if len(a) > len(b):
        a, b = b, a
    return sum(v * b.get(k, 0.0) for k, v in a.items())


def _centroid(vectors: list[dict[str, float]]) -> dict[str, float]:
    if not vectors:
        return {}
    acc: dict[str, float] = defaultdict(float)
    for vec in vectors:
        for term, val in vec.items():
            acc[term] += val
    m = len(vectors)
    merged = {k: v / m for k, v in acc.items()}
    norm = math.sqrt(sum(v * v for v in merged.values())) or 1.0
    return {k: v / norm for k, v in merged.items()}


@dataclass
class _CentroidModel:
    """one-vs-rest 最近质心模型（保留旧接口，供单标签场景直接使用）。"""

    labels: list[str]
    idf: dict[str, float]
    centroids: dict[str, dict[str, float]] = field(default_factory=dict)
    ngram: int = 2

    def predict(self, text: str) -> tuple[str, float]:
        vec = vectorize(text, self.idf, self.ngram)
        best_label = self.labels[0]
        best_score = -1.0
        for label, centroid in self.centroids.items():
            score = cosine(vec, centroid)
            if score > best_score:
                best_score = score
                best_label = label
        return best_label, best_score


def train_one_vs_rest(texts: list[str], labels: list[str], label_set: list[str]) -> _CentroidModel:
    docs = [tokenize(t) for t in texts]
    vectors, idf = build_tfidf(docs)
    model = _CentroidModel(labels=label_set, idf=idf)
    for label in label_set:
        pos_vecs = [v for v, l in zip(vectors, labels) if l == label]
        model.centroids[label] = _centroid(pos_vecs)
    return model


# ---------------------------------------------------------------------------
# 指标
# ---------------------------------------------------------------------------
def _macro_f1(per_label: dict[str, dict[str, float]]) -> dict[str, float]:
    if not per_label:
        return {"precision": 0.0, "recall": 0.0, "f1": 0.0}
    n = len(per_label)
    return {
        "precision": sum(v["precision"] for v in per_label.values()) / n,
        "recall": sum(v["recall"] for v in per_label.values()) / n,
        "f1": sum(v["f1"] for v in per_label.values()) / n,
    }


def _per_label_scores(y_true: list[str], y_pred: list[str], label_set: list[str]) -> dict[str, dict[str, float]]:
    per_label: dict[str, dict[str, float]] = {}
    for label in label_set:
        tp = sum(1 for t, p in zip(y_true, y_pred) if t == label and p == label)
        fp = sum(1 for t, p in zip(y_true, y_pred) if t != label and p == label)
        fn = sum(1 for t, p in zip(y_true, y_pred) if t == label and p != label)
        precision = tp / (tp + fp) if (tp + fp) else 0.0
        recall = tp / (tp + fn) if (tp + fn) else 0.0
        f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
        per_label[label] = {
            "precision": precision,
            "recall": recall,
            "f1": f1,
            "support": sum(1 for t in y_true if t == label),
        }
    return per_label


def evaluate_single_label(texts: list[str], y_true: list[str], label_set: list[str]) -> dict[str, Any]:
    """在给定数据上训练并评估单标签（用于自检/测试）。"""
    model = train_one_vs_rest(texts, y_true, label_set)
    y_pred = [model.predict(t)[0] for t in texts]
    correct = sum(int(t == p) for t, p in zip(y_true, y_pred))
    per_label = _per_label_scores(y_true, y_pred, label_set)
    confusion: dict[str, dict[str, int]] = {t: {p: 0 for p in label_set} for t in label_set}
    for t, p in zip(y_true, y_pred):
        confusion[t][p] += 1
    return {
        "accuracy": correct / len(y_true) if y_true else 0.0,
        "macro": _macro_f1(per_label),
        "per_label": per_label,
        "confusion_matrix": confusion,
        "sample_count": len(y_true),
    }


# ---------------------------------------------------------------------------
# 样本构造
# ---------------------------------------------------------------------------
def _event_text(sample: dict[str, Any]) -> str:
    """只用“标签之前即可观测”的字段，避免把标签泄漏进特征。"""
    parts: list[str] = [
        str(sample.get("indicator_name") or ""),
        str(sample.get("fact_raw") or sample.get("indicator_fact") or ""),
        str(sample.get("forecast_raw") or sample.get("indicator_forecast") or ""),
        str(sample.get("former_raw") or sample.get("indicator_former") or ""),
    ]
    country = sample.get("home_country")
    if country is not None:
        parts.append(f"country{country}")
    return " ".join(p for p in parts if p)


def _normalize_group_name(name: str) -> str:
    text = re.sub(r"[\s\d]", "", (name or "").lower())
    return text or "unknown"


def _group_key(sample: dict[str, Any]) -> str:
    """事件组：显式 event_group 优先；否则按 公布日 + 国家 + 归一化指标名 分组。"""
    explicit = sample.get("event_group")
    if explicit:
        return str(explicit)
    release = normalize_timestamp(sample.get("release_at")) or ""
    date_part = release[:10]
    return f"{date_part}|{sample.get('home_country')}|{_normalize_group_name(str(sample.get('indicator_name') or ''))}"


def _target_label(sample: dict[str, Any], target: str) -> Any:
    if target == "event_type":
        return sample.get("event_type") or None
    if target == "sentiment":
        return sample.get("sentiment") or None
    if target == "macro_meaning":
        return list(sample.get("macro_meaning") or [])
    if target == "horizon":
        return sample.get("horizon") or None
    if target == "importance":
        return sample.get("importance") or None
    if target == "intensity":
        directions = sample.get("asset_directions") or {}
        for asset in ("equity", "bond", "fx", "commodity"):
            entry = directions.get(asset) or {}
            direction = entry.get("direction")
            score = entry.get("score")
            if score is None:
                continue
            if direction in ("mixed", "uncertain"):
                # 方向不明确时不虚构精确评分
                continue
            return str(int(score))
        return None
    if target.startswith("direction:"):
        asset = target.split(":", 1)[1]
        return ((sample.get("asset_directions") or {}).get(asset) or {}).get("direction") or None
    return None


def _rule_prediction(sample: dict[str, Any], target: str) -> str | None:
    """规则基线：不依赖训练标签，仅用事件字段与数值关系。"""
    name = str(sample.get("indicator_name") or "")
    lowered = name.lower()
    if target == "event_type":
        if any(k in lowered for k in ("cpi", "pmi", "gdp", "就业", "非农", "失业率", "零售", "工业增加值")):
            return "economic_data"
        if any(k in lowered for k in ("降息", "加息", "降准", "利率决议", "美联储", "央行", "mlf", "lpr")):
            return "central_bank"
        if any(k in lowered for k in ("财政", "预算", "税收", "补贴", "国债发行")):
            return "fiscal"
        if any(k in lowered for k in ("监管", "处罚", "合规", "牌照", "备案")):
            return "regulatory"
        if any(k in lowered for k in ("地缘", "冲突", "制裁", "战争", "关税")):
            return "geopolitical"
        return "other"
    if target.startswith("direction:"):
        bull = any(k in lowered for k in ("降息", "降准", "宽松", "刺激", "超预期增长", "补贴"))
        bear = any(k in lowered for k in ("加息", "缩表", "收紧", "制裁", "冲突", "衰退"))
        if bull and bear:
            return "mixed"
        if bull:
            return "positive"
        if bear:
            return "negative"
        fact, forecast = resolve_values(sample)
        gap = compare_values(fact, forecast)
        if gap == "no_forecast":
            return "uncertain"
        polarity = indicator_polarity(name)
        if gap == "in_line":
            return "neutral"
        good = (gap == "above") == (polarity > 0)
        return "positive" if good else "negative"
    return None


# ---------------------------------------------------------------------------
# 切分
# ---------------------------------------------------------------------------
def _split_by_group(
    samples: list[dict[str, Any]],
    test_ratio: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], str | None]:
    """按事件组 + 时间切分，返回 (训练集, 测试集, 排除样本, 切分说明)。

    同一事件组必须落在同一侧；近重复文本（归一化后相同）合并到同一组。
    若全部样本属于同一事件组（无法按组切分），退化为按单条时间切分并给出说明。
    """
    excluded: list[dict[str, Any]] = []
    valid: list[dict[str, Any]] = []
    for sample in samples:
        ts = normalize_timestamp(sample.get("release_at"))
        if ts is None:
            reason = "release_at_missing" if not sample.get("release_at") else "release_at_invalid"
            excluded.append({**sample, "exclude_reason": reason})
            continue
        valid.append({**sample, "_ts": ts, "_group": _group_key(sample)})

    # 近重复文本合并：同一公布日内文本指纹相同的样本强制同组（多来源报道同一事件），
    # 不同公布日即使文本相同（如每月重复的同一指标）不合并，否则会把时间序列压成一组。
    text_group: dict[str, str] = {}
    for sample in valid:
        fingerprint = sample["_ts"][:10] + "|" + " ".join(tokenize(_event_text(sample)))
        existing = text_group.get(fingerprint)
        if existing and existing != sample["_group"]:
            sample["_group"] = existing
        else:
            text_group[fingerprint] = sample["_group"]

    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for sample in valid:
        groups[sample["_group"]].append(sample)

    ordered = sorted(
        groups.values(),
        key=lambda members: (min(m["_ts"] for m in members), members[0]["_group"]),
    )
    if not ordered:
        return [], [], excluded, None

    if len(ordered) == 1:
        # 全部样本同组：无法按事件组切分，退化为按单条时间切分（明确记录）
        members = sorted(ordered[0], key=lambda m: m["_ts"])
        n_test = max(1, int(len(members) * test_ratio)) if len(members) >= 5 else 0
        return (
            members[: len(members) - n_test],
            members[len(members) - n_test :] if n_test else [],
            excluded,
            "全部样本属于同一事件组，已退化为按单条时间切分，存在同事件跨集合风险。",
        )

    total = sum(len(m) for m in ordered)
    target_train = int(total * (1.0 - test_ratio))
    train: list[dict[str, Any]] = []
    test: list[dict[str, Any]] = []
    for members in ordered:
        if len(train) < target_train:
            train.extend(members)
        else:
            test.extend(members)
    if not test:
        # 至少留最后一组做测试，避免“测试集为空”掩盖泛化能力
        last = ordered[-1]
        train = [s for s in train if s["_group"] != last[0]["_group"]]
        test = list(last)
    return train, test, excluded, None


# ---------------------------------------------------------------------------
# 单标签目标
# ---------------------------------------------------------------------------
def _train_single(
    target: str,
    train: list[dict[str, Any]],
    test: list[dict[str, Any]],
) -> dict[str, Any]:
    y_train_pairs = [(s, _target_label(s, target)) for s in train]
    y_test_pairs = [(s, _target_label(s, target)) for s in test]
    train_scoped = [(s, y) for s, y in y_train_pairs if y is not None]
    test_scoped = [(s, y) for s, y in y_test_pairs if y is not None]

    distribution = dict(Counter(y for _, y in train_scoped))
    detail: dict[str, Any] = {
        "kind": "single",
        "label": next((c["label"] for c in MODEL_TARGETS if c["name"] == target), target),
        "baseline": next((c["baseline"] for c in MODEL_TARGETS if c["name"] == target), "majority"),
        "train_samples": len(train_scoped),
        "test_samples": len(test_scoped),
        "skipped_samples": (len(train) - len(train_scoped)) + (len(test) - len(test_scoped)),
        "label_distribution": distribution,
        "warnings": [],
        "status": "trained",
        "metrics": {},
        "baseline_metrics": {},
        "error_samples": [],
    }

    labels = sorted(distribution)
    if len(train_scoped) < MIN_TARGET_SAMPLES:
        detail["status"] = "insufficient_samples"
        detail["warnings"].append(
            f"目标 {target} 训练样本仅 {len(train_scoped)} 条，低于 {MIN_TARGET_SAMPLES}，不训练。"
        )
        return detail
    if len(labels) < MIN_TARGET_CLASSES:
        detail["status"] = "insufficient_classes"
        detail["warnings"].append(
            f"目标 {target} 仅 {len(labels)} 个类别，低于 {MIN_TARGET_CLASSES}，不训练。"
        )
        return detail
    small = [label for label, count in distribution.items() if count < MIN_PER_CLASS]
    if small:
        detail["warnings"].append(
            f"目标 {target} 类别 {small} 训练样本少于 {MIN_PER_CLASS}，对应指标不稳定。"
        )

    texts_train = [_event_text(s) for s, _ in train_scoped]
    y_train = [y for _, y in train_scoped]
    model = train_one_vs_rest(texts_train, y_train, labels)

    detail["artifact"] = {
        "kind": "single",
        "labels": labels,
        "centroids": model.centroids,
        "idf": model.idf,
        "label_distribution": distribution,
    }

    # 测试集评估
    if test_scoped:
        texts_test = [_event_text(s) for s, _ in test_scoped]
        y_test = [y for _, y in test_scoped]
        preds = [model.predict(t)[0] for t in texts_test]
        correct = sum(int(t == p) for t, p in zip(y_test, preds))
        per_label = _per_label_scores(y_test, preds, labels)
        confusion = {t: {p: 0 for p in labels} for t in labels}
        for t, p in zip(y_test, preds):
            confusion.setdefault(t, {}).setdefault(p, 0)
            confusion[t][p] += 1
        detail["metrics"] = {
            "accuracy": correct / len(y_test),
            "macro": _macro_f1(per_label),
            "per_label": per_label,
            "confusion_matrix": confusion,
            "sample_count": len(y_test),
        }
        detail["error_samples"] = [
            {
                "event_id": s.get("event_id"),
                "indicator_name": s.get("indicator_name"),
                "release_at": s.get("release_at"),
                "expected": t,
                "predicted": p,
            }
            for s, t, p in zip([s for s, _ in test_scoped], y_test, preds)
            if t != p
        ][:MAX_ERROR_SAMPLES]

        # 基线对照
        baseline_name = detail["baseline"]
        if baseline_name == "rule":
            rule_preds = [_rule_prediction(s, target) for s, _ in test_scoped]
            pairs = [(t, p) for t, p in zip(y_test, rule_preds) if p is not None]
            if pairs:
                rule_correct = sum(int(t == p) for t, p in pairs)
                rule_per_label = _per_label_scores(
                    [t for t, _ in pairs], [p for _, p in pairs], labels
                )
                detail["baseline_metrics"] = {
                    "name": "rule",
                    "coverage": len(pairs) / len(y_test),
                    "accuracy": rule_correct / len(pairs),
                    "macro_f1": _macro_f1(rule_per_label)["f1"],
                    "sample_count": len(pairs),
                }
        if not detail["baseline_metrics"]:
            majority = Counter(y_train).most_common(1)[0][0]
            majority_correct = sum(int(t == majority) for t in y_test)
            detail["baseline_metrics"] = {
                "name": "majority_class",
                "majority_label": majority,
                "accuracy": majority_correct / len(y_test),
                "macro_f1": None,
                "sample_count": len(y_test),
            }
        if detail["baseline_metrics"]["accuracy"] is not None:
            detail["metrics"]["delta_vs_baseline"] = (
                detail["metrics"]["accuracy"] - detail["baseline_metrics"]["accuracy"]
            )
    else:
        detail["warnings"].append("测试集为空，仅训练未评估，不代表泛化能力。")

    return detail


# ---------------------------------------------------------------------------
# 多标签目标
# ---------------------------------------------------------------------------
def _train_multi(
    target: str,
    train: list[dict[str, Any]],
    test: list[dict[str, Any]],
) -> dict[str, Any]:
    train_pairs = [(s, _target_label(s, target) or []) for s in train]
    test_pairs = [(s, _target_label(s, target) or []) for s in test]
    train_scoped = [(s, y) for s, y in train_pairs if y]
    test_scoped = [(s, y) for s, y in test_pairs if y]

    distribution: Counter[str] = Counter()
    for _, labels in train_scoped:
        distribution.update(labels)
    detail: dict[str, Any] = {
        "kind": "multi",
        "label": next((c["label"] for c in MODEL_TARGETS if c["name"] == target), target),
        "baseline": "majority",
        "train_samples": len(train_scoped),
        "test_samples": len(test_scoped),
        "skipped_samples": (len(train) - len(train_scoped)) + (len(test) - len(test_scoped)),
        "label_distribution": dict(distribution),
        "warnings": [],
        "status": "trained",
        "metrics": {},
        "baseline_metrics": {},
        "error_samples": [],
    }
    labels = [label for label, count in distribution.items() if count >= 1]
    if len(train_scoped) < MIN_TARGET_SAMPLES:
        detail["status"] = "insufficient_samples"
        detail["warnings"].append(
            f"目标 {target} 训练样本仅 {len(train_scoped)} 条，低于 {MIN_TARGET_SAMPLES}，不训练。"
        )
        return detail
    if len(labels) < 2:
        detail["status"] = "insufficient_classes"
        detail["warnings"].append(f"目标 {target} 可用标签不足 2 个，不训练。")
        return detail
    small = [label for label, count in distribution.items() if count < MIN_PER_CLASS]
    if small:
        detail["warnings"].append(
            f"目标 {target} 标签 {small} 训练样本少于 {MIN_PER_CLASS}，对应指标不稳定。"
        )

    docs = [tokenize(_event_text(s)) for s, _ in train_scoped]
    vectors, idf = build_tfidf(docs)
    discriminators: dict[str, dict[str, Any]] = {}
    for label in labels:
        pos = [v for v, (_, y) in zip(vectors, train_scoped) if label in y]
        neg = [v for v, (_, y) in zip(vectors, train_scoped) if label not in y]
        if not pos or not neg:
            continue
        discriminators[label] = {"pos": _centroid(pos), "neg": _centroid(neg)}
    labels = sorted(discriminators)
    if len(labels) < 2:
        detail["status"] = "insufficient_classes"
        detail["warnings"].append(f"目标 {target} 可判别标签不足 2 个，不训练。")
        return detail

    detail["artifact"] = {
        "kind": "multi",
        "labels": labels,
        "discriminators": discriminators,
        "idf": idf,
        "label_distribution": dict(distribution),
    }

    if test_scoped:
        y_true: list[set[str]] = [set(y) for _, y in test_scoped]
        y_pred: list[set[str]] = []
        for s, _ in test_scoped:
            vec = vectorize(_event_text(s), idf)
            predicted = {
                label for label, disc in discriminators.items()
                if cosine(vec, disc["pos"]) > cosine(vec, disc["neg"])
            }
            y_pred.append(predicted)

        tp = sum(len(t & p) for t, p in zip(y_true, y_pred))
        fp = sum(len(p - t) for t, p in zip(y_true, y_pred))
        fn = sum(len(t - p) for t, p in zip(y_true, y_pred))
        micro_p = tp / (tp + fp) if (tp + fp) else 0.0
        micro_r = tp / (tp + fn) if (tp + fn) else 0.0
        micro_f1 = 2 * micro_p * micro_r / (micro_p + micro_r) if (micro_p + micro_r) else 0.0
        per_label: dict[str, dict[str, float]] = {}
        for label in labels:
            label_tp = sum(1 for t, p in zip(y_true, y_pred) if label in t and label in p)
            label_fp = sum(1 for t, p in zip(y_true, y_pred) if label not in t and label in p)
            label_fn = sum(1 for t, p in zip(y_true, y_pred) if label in t and label not in p)
            p_ = label_tp / (label_tp + label_fp) if (label_tp + label_fp) else 0.0
            r_ = label_tp / (label_tp + label_fn) if (label_tp + label_fn) else 0.0
            f_ = 2 * p_ * r_ / (p_ + r_) if (p_ + r_) else 0.0
            per_label[label] = {
                "precision": p_, "recall": r_, "f1": f_,
                "support": sum(1 for t in y_true if label in t),
            }
        active = {k: v for k, v in per_label.items() if v["support"] > 0}
        detail["metrics"] = {
            "micro": {"precision": micro_p, "recall": micro_r, "f1": micro_f1},
            "macro": _macro_f1(active),
            "per_label": per_label,
            "exact_match": sum(1 for t, p in zip(y_true, y_pred) if t == p) / len(y_true),
            "sample_count": len(y_true),
        }
        detail["error_samples"] = [
            {
                "event_id": s.get("event_id"),
                "indicator_name": s.get("indicator_name"),
                "expected": sorted(t),
                "predicted": sorted(p),
            }
            for s, t, p in zip([s for s, _ in test_scoped], y_true, y_pred)
            if t != p
        ][:MAX_ERROR_SAMPLES]
        # 多标签基线：始终预测训练集中出现频率最高的标签集合（多数集合）
        common = [label for label, _ in Counter(distribution).most_common(1)]
        baseline_preds = [set(common) for _ in y_true]
        b_tp = sum(len(t & p) for t, p in zip(y_true, baseline_preds))
        b_fp = sum(len(p - t) for t, p in zip(y_true, baseline_preds))
        b_fn = sum(len(t - p) for t, p in zip(y_true, baseline_preds))
        b_p = b_tp / (b_tp + b_fp) if (b_tp + b_fp) else 0.0
        b_r = b_tp / (b_tp + b_fn) if (b_tp + b_fn) else 0.0
        b_f1 = 2 * b_p * b_r / (b_p + b_r) if (b_p + b_r) else 0.0
        detail["baseline_metrics"] = {
            "name": "most_frequent_label_set",
            "labels": common,
            "micro_f1": b_f1,
            "sample_count": len(y_true),
        }
        detail["metrics"]["delta_vs_baseline"] = micro_f1 - b_f1
    else:
        detail["warnings"].append("测试集为空，仅训练未评估，不代表泛化能力。")

    return detail


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def run_training(
    confirmed: list[dict[str, Any]],
    *,
    spec_version: str,
    feature_version: str = FEATURE_VERSION,
    test_ratio: float = 0.2,
) -> dict[str, Any]:
    """在已确认样本上做多目标任务训练与评估。

    ``confirmed`` 每条需含：event_id、release_at、以及标注字段；
    若同时提供 indicator_name / fact_raw / forecast_raw / former_raw / home_country，
    特征与规则基线会更准确。
    """
    warnings: list[str] = []
    sample_count = len(confirmed)
    if sample_count < MIN_TRAIN_SAMPLES:
        warnings.append(
            f"已确认样本仅 {sample_count} 条，低于最小训练样本数 {MIN_TRAIN_SAMPLES}，"
            "结果仅供参考，不应作为可靠分类器。"
        )

    train, test, excluded, split_note = _split_by_group(confirmed, test_ratio)
    if split_note:
        warnings.append(split_note)
    if excluded:
        reasons = Counter(sample["exclude_reason"] for sample in excluded)
        warnings.append(
            f"排除 {len(excluded)} 条时间不可用样本（{dict(reasons)}），不参与训练与评估。"
        )

    targets: dict[str, Any] = {}
    artifacts: dict[str, Any] = {}
    for cfg in MODEL_TARGETS:
        name = cfg["name"]
        if cfg["kind"] == "multi":
            detail = _train_multi(name, train, test)
        else:
            detail = _train_single(name, train, test)
        artifact = detail.pop("artifact", None)
        if artifact is not None:
            artifacts[name] = artifact
        targets[name] = detail

    trained = [n for n, d in targets.items() if d["status"] == "trained" and d["metrics"]]
    skipped = [n for n, d in targets.items() if d["status"] != "trained"]
    macro_f1s = [
        d["metrics"]["macro"]["f1"] for d in targets.values()
        if d["metrics"].get("macro") and d["metrics"]["macro"].get("f1") is not None
    ]
    deltas = [
        d["metrics"]["delta_vs_baseline"] for d in targets.values()
        if isinstance(d["metrics"], dict) and d["metrics"].get("delta_vs_baseline") is not None
    ]

    primary = targets.get("direction:equity") or {}
    primary_metrics = primary.get("metrics") or {}
    summary = {
        "targets_trained": len(trained),
        "targets_skipped": len(skipped),
        "skipped_targets": skipped,
        "mean_macro_f1": (sum(macro_f1s) / len(macro_f1s)) if macro_f1s else None,
        "mean_delta_vs_baseline": (sum(deltas) / len(deltas)) if deltas else None,
    }
    if not trained:
        warnings.append("没有任何目标达到训练条件，未产出可用模型。")

    # 兼容既有字段：metrics.test_accuracy / metrics.macro 指向主目标（股票方向）
    metrics: dict[str, Any] = {
        "summary": summary,
        "test_accuracy": primary_metrics.get("accuracy"),
        "macro": primary_metrics.get("macro"),
        "primary_target": "direction:equity",
    }

    return {
        "sample_count": sample_count,
        "train_count": len(train),
        "test_count": len(test),
        "excluded_count": len(excluded),
        "excluded_samples": [
            {
                "event_id": s.get("event_id"),
                "release_at": s.get("release_at"),
                "reason": s["exclude_reason"],
            }
            for s in excluded
        ][:200],
        "metrics": metrics,
        "per_class": primary_metrics.get("per_label") or {},
        "targets": targets,
        "warnings": warnings,
        "train_start": normalize_timestamp(train[0].get("release_at")) if train else None,
        "train_end": normalize_timestamp(train[-1].get("release_at")) if train else None,
        "test_start": normalize_timestamp(test[0].get("release_at")) if test else None,
        "test_end": normalize_timestamp(test[-1].get("release_at")) if test else None,
        "spec_version": spec_version,
        "feature_version": feature_version,
        "confidence_source": CONFIDENCE_SOURCE,
        "artifact": {
            "spec_version": spec_version,
            "feature_version": feature_version,
            "targets": artifacts,
            "trained_at": None,  # 由 service 填充，保持纯函数可测
        },
    }


# ---------------------------------------------------------------------------
# 推理
# ---------------------------------------------------------------------------
def _confidence_from_margin(margin: float) -> str:
    if margin >= 0.15:
        return "high"
    if margin >= 0.05:
        return "medium"
    return "low"


def _evidence(vec: dict[str, float], centroid: dict[str, float], top: int = 5) -> list[str]:
    shared = [(term, vec[term] * centroid.get(term, 0.0)) for term in vec if term in centroid]
    shared.sort(key=lambda item: item[1], reverse=True)
    return [term for term, score in shared[:top] if score > 0]


def predict_with_artifact(
    artifact: dict[str, Any],
    event: dict[str, Any],
) -> dict[str, Any]:
    """用训练产物对单个事件生成候选建议（仅建议，不写人工标签）。

    返回 ``{"targets": {...}, "confidence_source": ..., "model_version": ...}``。
    ``targets[target]`` 含 ``prediction`` / ``confidence`` / ``margin`` / ``evidence``。
    """
    payload = artifact.get("payload") or artifact
    spec_payload = payload.get("targets") or {}
    text = _event_text(event)

    result: dict[str, Any] = {
        "model_version": artifact.get("model_version"),
        "confidence_source": CONFIDENCE_SOURCE,
        "targets": {},
    }
    for target_name, detail in spec_payload.items():
        kind = detail.get("kind")
        idf = detail.get("idf") or {}
        vec = vectorize(text, idf) if idf else {}
        if kind == "single":
            labels: list[str] = detail.get("labels") or []
            centroids: dict[str, dict[str, float]] = detail.get("centroids") or {}
            scored = sorted(
                ((label, cosine(vec, centroids.get(label, {}))) for label in labels),
                key=lambda item: item[1],
                reverse=True,
            )
            if not scored:
                continue
            best_label, best_score = scored[0]
            second = scored[1][1] if len(scored) > 1 else 0.0
            margin = (best_score - second) / best_score if best_score > 0 else 0.0
            result["targets"][target_name] = {
                "prediction": best_label,
                "confidence": _confidence_from_margin(margin),
                "margin": round(margin, 4),
                "similarity": round(best_score, 4),
                "evidence": _evidence(vec, centroids.get(best_label, {})),
                "base_rates": detail.get("label_distribution") or {},
            }
        elif kind == "multi":
            discriminators: dict[str, dict[str, Any]] = detail.get("discriminators") or {}
            chosen: list[str] = []
            margins: dict[str, float] = {}
            evidence: list[str] = []
            for label, disc in discriminators.items():
                pos = cosine(vec, disc.get("pos", {}))
                neg = cosine(vec, disc.get("neg", {}))
                if pos > neg:
                    chosen.append(label)
                    margins[label] = pos - neg
                    evidence.extend(_evidence(vec, disc.get("pos", {}), top=3))
            max_margin = max(margins.values()) if margins else 0.0
            result["targets"][target_name] = {
                "prediction": sorted(chosen),
                "confidence": _confidence_from_margin(max_margin),
                "margin": round(max_margin, 4),
                "evidence": list(dict.fromkeys(evidence))[:8],
                "base_rates": detail.get("label_distribution") or {},
            }
    return result
