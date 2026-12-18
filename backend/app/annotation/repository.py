"""宏观事件标注数据访问层（独立 SQLite：annotation.db）。

四张表：
- ``macro_annotation``：当前标注（每条 event_id 一行），含乐观锁 version。
- ``macro_annotation_history``：审计历史，每次状态变更或内容修改追加一行快照。
- ``macro_model_prediction``：模型/规则/大模型建议，按 (event_id, model_version) 唯一，
  永远只是建议，不覆盖已确认人工标签。
- ``macro_model_run``：模型训练与评估记录，含样本范围、时间切分、指标、是否生效。

与 ``event_calendar`` 的关联通过 ``event_id`` 字符串，不做跨库外键。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS macro_annotation (
    event_id        TEXT PRIMARY KEY,
    version         INTEGER NOT NULL DEFAULT 1,
    status          TEXT NOT NULL DEFAULT 'draft',
    event_type      TEXT,
    sentiment       TEXT,           -- 对相关公司/行业的利好利空：positive/negative/neutral/uncertain
    macro_meaning   TEXT,           -- JSON 数组
    asset_directions TEXT,          -- JSON 对象 {asset: {direction, score}}
    confidence      TEXT,
    rationale       TEXT,
    horizon         TEXT,           -- short / medium / long
    importance      TEXT,           -- low / medium / high
    assignee        TEXT,           -- 当前领取人（任务分配）
    claimed_at      TEXT,
    event_group     TEXT,           -- 同一事件多来源分组的稳定 key
    period          TEXT,           -- 数据所属时期，如 2026-01
    release_at      TEXT,           -- 数据公布时间
    event_at        TEXT,           -- 事件发生时间（可为空）
    ingested_at     TEXT,           -- 入库时间
    spec_version    TEXT NOT NULL,
    annotator       TEXT,
    reviewer        TEXT,
    annotated_at    TEXT,
    reviewed_at     TEXT,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_macro_annotation_status ON macro_annotation(status);
CREATE INDEX IF NOT EXISTS idx_macro_annotation_event_type ON macro_annotation(event_type);

-- 第二名标注者的独立标注，仅用于分歧比对与仲裁留痕，不参与状态机
CREATE TABLE IF NOT EXISTS macro_annotation_peer (
    event_id        TEXT NOT NULL,
    annotator       TEXT NOT NULL,
    version         INTEGER NOT NULL DEFAULT 1,
    event_type      TEXT,
    sentiment       TEXT,
    macro_meaning   TEXT,
    asset_directions TEXT,
    confidence      TEXT,
    rationale       TEXT,
    horizon         TEXT,
    importance      TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    PRIMARY KEY (event_id, annotator)
);
CREATE INDEX IF NOT EXISTS idx_macro_annotation_peer_event ON macro_annotation_peer(event_id);

CREATE TABLE IF NOT EXISTS macro_annotation_history (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id        TEXT NOT NULL,
    version         INTEGER NOT NULL,
    status          TEXT NOT NULL,
    snapshot        TEXT NOT NULL,   -- JSON 完整标签快照
    action          TEXT NOT NULL,
    actor           TEXT,
    note            TEXT,
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_macro_annotation_history_event ON macro_annotation_history(event_id, id DESC);

CREATE TABLE IF NOT EXISTS macro_model_prediction (
    event_id        TEXT NOT NULL,
    model_version   TEXT NOT NULL,
    source          TEXT NOT NULL,
    event_type      TEXT,
    macro_meaning   TEXT,
    asset_directions TEXT,
    confidence      TEXT,
    rationale       TEXT,
    evidence        TEXT,           -- JSON：命中规则/特征/输入摘要
    created_at      TEXT NOT NULL,
    PRIMARY KEY (event_id, model_version)
);
CREATE INDEX IF NOT EXISTS idx_macro_model_prediction_version ON macro_model_prediction(model_version);

-- 精选资讯采样：类型均衡的标注候选集（100 条，来自真实新闻库，可由 admin 重新生成）
CREATE TABLE IF NOT EXISTS annotation_news_sample (
    position   INTEGER PRIMARY KEY,
    event_id   TEXT NOT NULL UNIQUE,
    category   TEXT NOT NULL,
    title      TEXT NOT NULL,
    trade_date TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS macro_model_run (
    model_version   TEXT PRIMARY KEY,
    spec_version    TEXT NOT NULL,
    feature_version TEXT NOT NULL,
    train_start     TEXT,
    train_end       TEXT,
    test_start      TEXT,
    test_end        TEXT,
    sample_count    INTEGER NOT NULL DEFAULT 0,
    train_count     INTEGER NOT NULL DEFAULT 0,
    test_count      INTEGER NOT NULL DEFAULT 0,
    metrics         TEXT,             -- JSON
    per_class       TEXT,             -- JSON
    warnings        TEXT,             -- JSON 数组
    targets         TEXT,             -- JSON：各训练目标的样本量/分布/指标/错误样本
    excluded_count  INTEGER NOT NULL DEFAULT 0,
    is_active       INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL
);

-- 训练产物（idf + 各目标质心），仅用于生成候选建议，不写入人工标签
CREATE TABLE IF NOT EXISTS macro_model_artifact (
    model_version   TEXT PRIMARY KEY,
    spec_version    TEXT NOT NULL,
    feature_version TEXT NOT NULL,
    payload         TEXT NOT NULL,
    created_at      TEXT NOT NULL
);
"""

# 已存在库的增量迁移：SQLite 只支持 ADD COLUMN，逐条幂等执行
_MIGRATIONS: tuple[tuple[str, str, str], ...] = (
    ("macro_annotation", "horizon", "TEXT"),
    ("macro_annotation", "importance", "TEXT"),
    ("macro_annotation", "assignee", "TEXT"),
    ("macro_annotation", "claimed_at", "TEXT"),
    ("macro_annotation", "event_group", "TEXT"),
    # v3：预期差字段废弃，改为对相关公司/行业的利好利空（旧值不可映射，保留旧列不迁移）
    ("macro_annotation", "sentiment", "TEXT"),
    ("macro_annotation_peer", "sentiment", "TEXT"),
    ("macro_model_run", "targets", "TEXT"),
    ("macro_model_run", "excluded_count", "INTEGER NOT NULL DEFAULT 0"),
    ("macro_model_prediction", "evidence", "TEXT"),
)

# 依赖迁移新增列的索引，必须放在补列之后执行
_POST_MIGRATION_INDEXES: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_macro_annotation_assignee ON macro_annotation(assignee)",
    "CREATE INDEX IF NOT EXISTS idx_macro_annotation_importance ON macro_annotation(importance)",
)


def utc_now_iso() -> str:
    # 统一输出 YYYY-MM-DDTHH:MM:SS（无时区后缀），保证写入的 ingested_at 等字段能通过
    # normalize_timestamp 的严格校验；语义仍为 UTC。
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")


def _loads(raw: str | None) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


class AnnotationRepository:
    def __init__(self, db_path: str | Path) -> None:
        self._db_path = str(db_path)
        Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._db_path, timeout=10.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    def init_schema(self) -> None:
        with self._connect() as connection:
            connection.executescript(_SCHEMA)
            # 兼容已有 annotation.db：按需补列，不重建表、不丢数据
            for table, column, ddl in _MIGRATIONS:
                existing = {
                    row["name"]
                    for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
                }
                if column not in existing:
                    connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
            for statement in _POST_MIGRATION_INDEXES:
                connection.execute(statement)

    # ------------------------------------------------------------------ 标注
    def get_annotation(self, event_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM macro_annotation WHERE event_id = ?", (event_id,)
            ).fetchone()
        return self._row_to_annotation(row) if row else None

    def list_annotations(
        self,
        *,
        status: str | None = None,
        event_type: str | None = None,
        importance: str | None = None,
        assignee: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if event_type:
            clauses.append("event_type = ?")
            params.append(event_type)
        if importance:
            clauses.append("importance = ?")
            params.append(importance)
        if assignee:
            clauses.append("assignee = ?")
            params.append(assignee)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as connection:
            total = connection.execute(
                f"SELECT COUNT(*) FROM macro_annotation {where}", params
            ).fetchone()[0]
            rows = connection.execute(
                f"""
                SELECT * FROM macro_annotation {where}
                ORDER BY updated_at DESC, event_id DESC
                LIMIT ? OFFSET ?
                """,
                params + [limit, offset],
            ).fetchall()
        return [self._row_to_annotation(r) for r in rows], total

    def upsert_annotation(
        self,
        *,
        event_id: str,
        expected_version: int | None,
        data: dict[str, Any],
        actor: str,
        action: str,
        note: str | None = None,
    ) -> dict[str, Any]:
        """写入标注。若 ``expected_version`` 不为 None 且与当前不一致则抛 ValueError（乐观锁）。"""
        now = utc_now_iso()
        # SQLite 不能直接绑定 list/dict，JSON 列需序列化
        data = dict(data)
        if isinstance(data.get("macro_meaning"), list):
            data["macro_meaning"] = _dumps(data["macro_meaning"])
        if isinstance(data.get("asset_directions"), dict):
            data["asset_directions"] = _dumps(data["asset_directions"])
        with self._connect() as connection:
            existing = connection.execute(
                "SELECT version FROM macro_annotation WHERE event_id = ?", (event_id,)
            ).fetchone()
            if existing:
                current_version = int(existing["version"])
                if expected_version is not None and current_version != expected_version:
                    raise ValueError(
                        f"该记录已被他人更新（当前版本 {current_version}，期望 {expected_version}）"
                    )
                new_version = current_version + 1
                sets = ", ".join(f"{k} = ?" for k in data.keys())
                connection.execute(
                    f"UPDATE macro_annotation SET {sets}, version = ?, updated_at = ? WHERE event_id = ?",
                    [*data.values(), new_version, now, event_id],
                )
            else:
                new_version = 1
                columns = ["event_id", "version", "updated_at", *data.keys()]
                placeholders = ", ".join("?" for _ in columns)
                connection.execute(
                    f"INSERT INTO macro_annotation ({', '.join(columns)}) VALUES ({placeholders})",
                    [event_id, new_version, now, *data.values()],
                )

            snapshot = {k: v for k, v in data.items()}
            snapshot["version"] = new_version
            connection.execute(
                """
                INSERT INTO macro_annotation_history
                    (event_id, version, status, snapshot, action, actor, note, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    new_version,
                    data.get("status", "draft"),
                    _dumps(snapshot),
                    action,
                    actor,
                    note,
                    now,
                ),
            )
        annotation = self.get_annotation(event_id)
        assert annotation is not None
        return annotation

    def get_news_sample(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT position, event_id, category, title, trade_date, created_at "
                "FROM annotation_news_sample ORDER BY position"
            ).fetchall()
        return [dict(row) for row in rows]

    def replace_news_sample(self, rows: list[dict[str, Any]]) -> None:
        """整表替换精选采样集；调用方保证 rows 顺序即展示顺序（穿插排布）。"""
        now = utc_now_iso()
        with self._connect() as connection:
            connection.execute("DELETE FROM annotation_news_sample")
            connection.executemany(
                "INSERT INTO annotation_news_sample "
                "(position, event_id, category, title, trade_date, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (
                        index,
                        row["event_id"],
                        row["category"],
                        row["title"],
                        row.get("trade_date"),
                        now,
                    )
                    for index, row in enumerate(rows)
                ],
            )

    def list_history(self, event_id: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM macro_annotation_history WHERE event_id = ? ORDER BY id DESC",
                (event_id,),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "event_id": r["event_id"],
                "version": r["version"],
                "status": r["status"],
                "snapshot": _loads(r["snapshot"]),
                "action": r["action"],
                "actor": r["actor"],
                "note": r["note"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    # ------------------------------------------------------------------ 任务领取
    def try_claim(self, event_id: str, actor: str, *, spec_version: str, allow_takeover: bool = False) -> dict[str, Any]:
        """领取标注任务。已被他人领取且未允许接管时抛 ValueError（避免重复劳动）。"""
        now = utc_now_iso()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT version, assignee, status FROM macro_annotation WHERE event_id = ?",
                (event_id,),
            ).fetchone()
            if row is None:
                connection.execute(
                    """
                    INSERT INTO macro_annotation
                        (event_id, version, status, assignee, claimed_at, spec_version, updated_at)
                    VALUES (?, 1, 'draft', ?, ?, ?, ?)
                    """,
                    (event_id, actor, now, spec_version, now),
                )
                version = 1
            else:
                assignee = row["assignee"]
                if assignee and assignee != actor and not allow_takeover:
                    raise ValueError(f"该事件已由 {assignee} 领取，如需接管请显式声明")
                version = int(row["version"]) + 1
                connection.execute(
                    """
                    UPDATE macro_annotation
                    SET assignee = ?, claimed_at = ?, version = ?, updated_at = ?
                    WHERE event_id = ?
                    """,
                    (actor, now, version, now, event_id),
                )
            connection.execute(
                """
                INSERT INTO macro_annotation_history
                    (event_id, version, status, snapshot, action, actor, note, created_at)
                VALUES (?, ?, ?, ?, 'claim', ?, ?, ?)
                """,
                (
                    event_id,
                    version,
                    row["status"] if row is not None else "draft",
                    _dumps({"assignee": actor, "claimed_at": now}),
                    actor,
                    "领取标注任务",
                    now,
                ),
            )
        annotation = self.get_annotation(event_id)
        assert annotation is not None
        return annotation

    def release_claim(self, event_id: str, actor: str, *, note: str | None = None) -> dict[str, Any]:
        """释放领取。仅领取人本人或管理员可释放（是否管理员由调用方校验）。"""
        now = utc_now_iso()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT version, status, assignee FROM macro_annotation WHERE event_id = ?",
                (event_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"事件尚未领取：{event_id}")
            version = int(row["version"]) + 1
            connection.execute(
                """
                UPDATE macro_annotation
                SET assignee = NULL, claimed_at = NULL, version = ?, updated_at = ?
                WHERE event_id = ?
                """,
                (version, now, event_id),
            )
            connection.execute(
                """
                INSERT INTO macro_annotation_history
                    (event_id, version, status, snapshot, action, actor, note, created_at)
                VALUES (?, ?, ?, ?, 'release', ?, ?, ?)
                """,
                (event_id, version, row["status"], _dumps({"assignee": None}), actor, note, now),
            )
        annotation = self.get_annotation(event_id)
        assert annotation is not None
        return annotation

    # ------------------------------------------------------------------ 第二标注者
    def upsert_peer(self, *, event_id: str, annotator: str, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        payload = dict(data)
        for key in ("macro_meaning", "asset_directions"):
            if isinstance(payload.get(key), (list, dict)):
                payload[key] = _dumps(payload[key])
        with self._connect() as connection:
            existing = connection.execute(
                "SELECT version FROM macro_annotation_peer WHERE event_id = ? AND annotator = ?",
                (event_id, annotator),
            ).fetchone()
            version = (int(existing["version"]) + 1) if existing else 1
            columns = [
                "event_id", "annotator", "version", "event_type", "sentiment",
                "macro_meaning", "asset_directions", "confidence", "rationale",
                "horizon", "importance", "created_at", "updated_at",
            ]
            values = [
                event_id, annotator, version,
                payload.get("event_type"), payload.get("sentiment"),
                payload.get("macro_meaning"), payload.get("asset_directions"),
                payload.get("confidence"), payload.get("rationale"),
                payload.get("horizon"), payload.get("importance"),
                now, now,
            ]
            placeholders = ", ".join("?" for _ in columns)
            connection.execute(
                f"""
                INSERT INTO macro_annotation_peer ({', '.join(columns)})
                VALUES ({placeholders})
                ON CONFLICT(event_id, annotator) DO UPDATE SET
                    version = excluded.version,
                    event_type = excluded.event_type,
                    sentiment = excluded.sentiment,
                    macro_meaning = excluded.macro_meaning,
                    asset_directions = excluded.asset_directions,
                    confidence = excluded.confidence,
                    rationale = excluded.rationale,
                    horizon = excluded.horizon,
                    importance = excluded.importance,
                    updated_at = excluded.updated_at
                """,
                values,
            )
            connection.execute(
                """
                INSERT INTO macro_annotation_history
                    (event_id, version, status, snapshot, action, actor, note, created_at)
                VALUES (?, ?, 'peer', ?, 'peer_submit', ?, ?, ?)
                """,
                (event_id, version, _dumps(payload), annotator, "第二标注者独立标注", now),
            )
        return self.get_peer(event_id, annotator) or {}

    def get_peer(self, event_id: str, annotator: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM macro_annotation_peer WHERE event_id = ? AND annotator = ?",
                (event_id, annotator),
            ).fetchone()
        return self._row_to_peer(row) if row else None

    def list_peers(self, event_id: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM macro_annotation_peer WHERE event_id = ? ORDER BY updated_at DESC",
                (event_id,),
            ).fetchall()
        return [self._row_to_peer(r) for r in rows]

    def list_all_peers(self, limit: int = 20000) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM macro_annotation_peer ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [self._row_to_peer(r) for r in rows]

    # ------------------------------------------------------------------ 训练产物
    def save_artifact(self, *, model_version: str, spec_version: str, feature_version: str, payload: dict[str, Any]) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO macro_model_artifact
                    (model_version, spec_version, feature_version, payload, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(model_version) DO UPDATE SET
                    spec_version = excluded.spec_version,
                    feature_version = excluded.feature_version,
                    payload = excluded.payload,
                    created_at = excluded.created_at
                """,
                (model_version, spec_version, feature_version, _dumps(payload), utc_now_iso()),
            )

    def get_artifact(self, model_version: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM macro_model_artifact WHERE model_version = ?",
                (model_version,),
            ).fetchone()
        if not row:
            return None
        return {
            "model_version": row["model_version"],
            "spec_version": row["spec_version"],
            "feature_version": row["feature_version"],
            "payload": _loads(row["payload"]) or {},
            "created_at": row["created_at"],
        }

    # ------------------------------------------------------------------ 全量（导出/统计）
    def list_all_annotations(self, limit: int = 20000) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM macro_annotation ORDER BY release_at ASC, event_id ASC LIMIT ?",
                (limit,),
            ).fetchall()
        return [self._row_to_annotation(r) for r in rows]

    # ------------------------------------------------------------------ 模型预测
    def upsert_prediction(
        self,
        *,
        event_id: str,
        model_version: str,
        source: str,
        event_type: str | None,
        macro_meaning: list[str] | None,
        asset_directions: dict[str, dict[str, Any]] | None,
        confidence: str | None,
        rationale: str | None,
        evidence: dict[str, Any] | None = None,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO macro_model_prediction
                    (event_id, model_version, source, event_type, macro_meaning, asset_directions,
                     confidence, rationale, evidence, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(event_id, model_version) DO UPDATE SET
                    source = excluded.source,
                    event_type = excluded.event_type,
                    macro_meaning = excluded.macro_meaning,
                    asset_directions = excluded.asset_directions,
                    confidence = excluded.confidence,
                    rationale = excluded.rationale,
                    evidence = excluded.evidence,
                    created_at = excluded.created_at
                """,
                (
                    event_id,
                    model_version,
                    source,
                    event_type,
                    _dumps(macro_meaning) if macro_meaning is not None else None,
                    _dumps(asset_directions) if asset_directions is not None else None,
                    confidence,
                    rationale,
                    _dumps(evidence) if evidence is not None else None,
                    utc_now_iso(),
                ),
            )

    def get_predictions(self, event_id: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM macro_model_prediction WHERE event_id = ? ORDER BY created_at DESC",
                (event_id,),
            ).fetchall()
        return [self._row_to_prediction(r) for r in rows]

    # ------------------------------------------------------------------ 模型运行
    def save_model_run(self, run: dict[str, Any]) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO macro_model_run
                    (model_version, spec_version, feature_version, train_start, train_end,
                     test_start, test_end, sample_count, train_count, test_count,
                     metrics, per_class, warnings, targets, excluded_count, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(model_version) DO UPDATE SET
                    spec_version = excluded.spec_version,
                    feature_version = excluded.feature_version,
                    train_start = excluded.train_start, train_end = excluded.train_end,
                    test_start = excluded.test_start, test_end = excluded.test_end,
                    sample_count = excluded.sample_count, train_count = excluded.train_count,
                    test_count = excluded.test_count, metrics = excluded.metrics,
                    per_class = excluded.per_class, warnings = excluded.warnings,
                    targets = excluded.targets, excluded_count = excluded.excluded_count,
                    is_active = excluded.is_active, created_at = excluded.created_at
                """,
                (
                    run["model_version"],
                    run["spec_version"],
                    run["feature_version"],
                    run.get("train_start"),
                    run.get("train_end"),
                    run.get("test_start"),
                    run.get("test_end"),
                    run.get("sample_count", 0),
                    run.get("train_count", 0),
                    run.get("test_count", 0),
                    _dumps(run.get("metrics")),
                    _dumps(run.get("per_class")),
                    _dumps(run.get("warnings", [])),
                    _dumps(run.get("targets")),
                    run.get("excluded_count", 0),
                    1 if run.get("is_active") else 0,
                    run.get("created_at") or utc_now_iso(),
                ),
            )

    def list_model_runs(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM macro_model_run ORDER BY created_at DESC"
            ).fetchall()
        return [self._row_to_run(r) for r in rows]

    def get_active_model_run(self) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM macro_model_run WHERE is_active = 1 ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
        return self._row_to_run(row) if row else None

    def set_active_model(self, model_version: str) -> None:
        with self._connect() as connection:
            connection.execute("UPDATE macro_model_run SET is_active = 0")
            connection.execute(
                "UPDATE macro_model_run SET is_active = 1 WHERE model_version = ?",
                (model_version,),
            )

    # ------------------------------------------------------------------ 训练集
    def list_confirmed_annotations(self) -> list[dict[str, Any]]:
        """仅返回已确认的标注，用于训练集。"""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM macro_annotation WHERE status = 'confirmed' ORDER BY release_at ASC"
            ).fetchall()
        return [self._row_to_annotation(r) for r in rows]

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _row_to_annotation(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "event_id": row["event_id"],
            "version": row["version"],
            "status": row["status"],
            "event_type": row["event_type"],
            "sentiment": row["sentiment"],
            "macro_meaning": _loads(row["macro_meaning"]) or [],
            "asset_directions": _loads(row["asset_directions"]) or {},
            "confidence": row["confidence"],
            "rationale": row["rationale"],
            "horizon": row["horizon"] if "horizon" in row.keys() else None,
            "importance": row["importance"] if "importance" in row.keys() else None,
            "assignee": row["assignee"] if "assignee" in row.keys() else None,
            "claimed_at": row["claimed_at"] if "claimed_at" in row.keys() else None,
            "event_group": row["event_group"] if "event_group" in row.keys() else None,
            "period": row["period"],
            "release_at": row["release_at"],
            "event_at": row["event_at"],
            "ingested_at": row["ingested_at"],
            "spec_version": row["spec_version"],
            "annotator": row["annotator"],
            "reviewer": row["reviewer"],
            "annotated_at": row["annotated_at"],
            "reviewed_at": row["reviewed_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _row_to_peer(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "event_id": row["event_id"],
            "annotator": row["annotator"],
            "version": row["version"],
            "event_type": row["event_type"],
            "sentiment": row["sentiment"],
            "macro_meaning": _loads(row["macro_meaning"]) or [],
            "asset_directions": _loads(row["asset_directions"]) or {},
            "confidence": row["confidence"],
            "rationale": row["rationale"],
            "horizon": row["horizon"],
            "importance": row["importance"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _row_to_prediction(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "event_id": row["event_id"],
            "model_version": row["model_version"],
            "source": row["source"],
            "event_type": row["event_type"],
            "macro_meaning": _loads(row["macro_meaning"]) or [],
            "asset_directions": _loads(row["asset_directions"]) or {},
            "confidence": row["confidence"],
            "rationale": row["rationale"],
            "evidence": _loads(row["evidence"]) if "evidence" in row.keys() else None,
            "created_at": row["created_at"],
        }

    @staticmethod
    def _row_to_run(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "model_version": row["model_version"],
            "spec_version": row["spec_version"],
            "feature_version": row["feature_version"],
            "train_start": row["train_start"],
            "train_end": row["train_end"],
            "test_start": row["test_start"],
            "test_end": row["test_end"],
            "sample_count": row["sample_count"],
            "train_count": row["train_count"],
            "test_count": row["test_count"],
            "metrics": _loads(row["metrics"]),
            "per_class": _loads(row["per_class"]),
            "warnings": _loads(row["warnings"]) or [],
            "targets": _loads(row["targets"]),
            "excluded_count": row["excluded_count"] if "excluded_count" in row.keys() else 0,
            "is_active": bool(row["is_active"]),
            "created_at": row["created_at"],
        }
