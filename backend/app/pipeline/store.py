"""state.db：持久任务队列 + 市场状态快照 + 预警事件。

多 uvicorn worker 共用同一个 SQLite 文件：任务领取使用 ``BEGIN IMMEDIATE``
事务，保证同一条任务只会被一个 worker 拿到；开启 WAL 与 busy_timeout 处理并发写。
所有写入都是幂等的（状态按 trade_date 覆盖、预警按 (scope, rule, trade_date) 唯一），
因此回放同一段历史可以重复执行。
"""
from __future__ import annotations

import json
import logging
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")

TASK_PENDING = "pending"
TASK_RUNNING = "running"
TASK_SUCCEEDED = "succeeded"
TASK_FAILED = "failed"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS pipeline_tasks (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    task_type    TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'pending',
    params       TEXT NOT NULL DEFAULT '{}',
    result       TEXT,
    error        TEXT,
    attempts     INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    worker       TEXT,
    created_at   TEXT NOT NULL,
    started_at   TEXT,
    finished_at  TEXT
);

CREATE INDEX IF NOT EXISTS idx_pipeline_tasks_status ON pipeline_tasks(status, id);

CREATE TABLE IF NOT EXISTS market_states (
    trade_date  TEXT PRIMARY KEY,
    label       TEXT NOT NULL,
    trend       TEXT NOT NULL,
    vol_bucket  TEXT NOT NULL,
    confidence  REAL NOT NULL,
    breadth_20  REAL,
    details     TEXT NOT NULL,
    computed_at TEXT NOT NULL,
    task_id     INTEGER
);

CREATE TABLE IF NOT EXISTS alert_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_date TEXT NOT NULL,
    rule       TEXT NOT NULL,
    level      TEXT NOT NULL,
    scope      TEXT NOT NULL,
    value      REAL,
    threshold  REAL,
    message    TEXT NOT NULL,
    created_at TEXT NOT NULL,
    task_id    INTEGER,
    UNIQUE (scope, rule, trade_date)
);

CREATE INDEX IF NOT EXISTS idx_alert_events_date ON alert_events(trade_date DESC, id DESC);
-- 预警工作区常用过滤：按资产/级别 + 日期区间，日期列在后便于范围扫描后回表。
CREATE INDEX IF NOT EXISTS idx_alert_events_scope_date ON alert_events(scope, trade_date DESC);
CREATE INDEX IF NOT EXISTS idx_alert_events_level_date ON alert_events(level, trade_date DESC);
"""

# 少见但必须一致的排序：risk = 风险级别优先（high 在前），其次日期倒序、id 倒序。
ALERT_ORDERS = {
    "date": "trade_date DESC, id DESC",
    "risk": "CASE level WHEN 'high' THEN 0 ELSE 1 END, trade_date DESC, id DESC",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except ValueError:
        return default


class PipelineStore:
    def __init__(self, db_path: Path | str) -> None:
        self._db_path = Path(db_path)

    @property
    def db_path(self) -> Path:
        return self._db_path

    # ------------------------------------------------------------------ 基础
    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._db_path, timeout=10.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 10000")
        connection.execute("PRAGMA foreign_keys = ON")
        # WAL + NORMAL：每次提交不再强制 fsync 到磁盘，写入延迟从 ~20ms 降到 ~1ms 量级，
        # 崩溃最多丢失最后一个事务（任务可重放，状态与预警可重建）。
        connection.execute("PRAGMA synchronous = NORMAL")
        return connection

    def _retry(self, action: Callable[[], T], attempts: int = 5) -> T:
        """SQLite 写锁冲突时按指数退避重试。"""
        delay = 0.05
        for attempt in range(attempts):
            try:
                return action()
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower() or attempt == attempts - 1:
                    raise
                logger.warning("state.db 被占用，%.0f ms 后重试", delay * 1000)
                time.sleep(delay)
                delay *= 2
        raise RuntimeError("unreachable")

    def init_schema(self) -> None:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        logger.info("初始化状态库：%s", self._db_path)

        def _run() -> None:
            with self._connect() as connection:
                connection.execute("PRAGMA journal_mode = WAL")
                connection.executescript(SCHEMA_SQL)

        self._retry(_run)

    # ------------------------------------------------------------------ 任务
    def enqueue_task(
        self,
        task_type: str,
        params: dict[str, Any] | None = None,
        *,
        max_attempts: int = 3,
    ) -> dict[str, Any]:
        created_at = utc_now()

        def _run() -> int:
            with self._connect() as connection:
                cursor = connection.execute(
                    """
                    INSERT INTO pipeline_tasks (task_type, status, params, max_attempts, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (task_type, TASK_PENDING, json.dumps(params or {}, ensure_ascii=False), max_attempts, created_at),
                )
                return int(cursor.lastrowid)

        task_id = self._retry(_run)
        logger.info("任务入队：#%s type=%s", task_id, task_type)
        task = self.get_task(task_id)
        assert task is not None
        return task

    def claim_next_task(self, worker: str) -> dict[str, Any] | None:
        """原子领取最早的一条待处理任务。"""

        def _run() -> dict[str, Any] | None:
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT * FROM pipeline_tasks WHERE status = ? ORDER BY id LIMIT 1",
                    (TASK_PENDING,),
                ).fetchone()
                if row is None:
                    connection.execute("COMMIT")
                    return None
                started_at = utc_now()
                connection.execute(
                    """
                    UPDATE pipeline_tasks
                       SET status = ?, attempts = attempts + 1, started_at = ?, worker = ?
                     WHERE id = ?
                    """,
                    (TASK_RUNNING, started_at, worker, row["id"]),
                )
                connection.execute("COMMIT")
                task = dict(row)
            except Exception:
                try:
                    connection.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            finally:
                connection.close()
            task.update(
                status=TASK_RUNNING,
                attempts=int(task["attempts"]) + 1,
                started_at=started_at,
                worker=worker,
                params=_loads(task["params"], {}),
                result=_loads(task.get("result"), None),
            )
            return task

        return self._retry(_run)

    def complete_task(self, task_id: int, result: dict[str, Any]) -> None:
        def _run() -> None:
            with self._connect() as connection:
                connection.execute(
                    """
                    UPDATE pipeline_tasks
                       SET status = ?, result = ?, error = NULL, finished_at = ?
                     WHERE id = ?
                    """,
                    (TASK_SUCCEEDED, json.dumps(result, ensure_ascii=False), utc_now(), task_id),
                )

        self._retry(_run)

    def fail_task(self, task_id: int, error: str, *, retryable: bool = True) -> str:
        """记录失败；未超过重试次数时回到 pending，否则置为 failed。返回最终状态。"""

        def _run() -> str:
            with self._connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT attempts, max_attempts FROM pipeline_tasks WHERE id = ?", (task_id,)
                ).fetchone()
                if row is None:
                    connection.execute("COMMIT")
                    return TASK_FAILED
                can_retry = retryable and int(row["attempts"]) < int(row["max_attempts"])
                status = TASK_PENDING if can_retry else TASK_FAILED
                connection.execute(
                    """
                    UPDATE pipeline_tasks
                       SET status = ?, error = ?, finished_at = ?
                     WHERE id = ?
                    """,
                    (status, error, None if can_retry else utc_now(), task_id),
                )
                connection.execute("COMMIT")
                return status

        return self._retry(_run)

    def get_task(self, task_id: int) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM pipeline_tasks WHERE id = ?", (task_id,)).fetchone()
        return self._task_row(row) if row else None

    def list_tasks(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM pipeline_tasks ORDER BY id DESC LIMIT ?", (max(1, limit),)
            ).fetchall()
        return [self._task_row(row) for row in rows]

    @staticmethod
    def _task_row(row: sqlite3.Row) -> dict[str, Any]:
        task = dict(row)
        task["params"] = _loads(task.get("params"), {})
        task["result"] = _loads(task.get("result"), None)
        return task

    # ------------------------------------------------------------------ 状态
    def save_state(self, snapshot: dict[str, Any]) -> None:
        """按 trade_date 覆盖写入一条市场状态快照。"""

        def _run() -> None:
            with self._connect() as connection:
                connection.execute(
                    """
                    INSERT INTO market_states
                        (trade_date, label, trend, vol_bucket, confidence, breadth_20, details, computed_at, task_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(trade_date) DO UPDATE SET
                        label = excluded.label,
                        trend = excluded.trend,
                        vol_bucket = excluded.vol_bucket,
                        confidence = excluded.confidence,
                        breadth_20 = excluded.breadth_20,
                        details = excluded.details,
                        computed_at = excluded.computed_at,
                        task_id = excluded.task_id
                    """,
                    (
                        snapshot["trade_date"],
                        snapshot["label"],
                        snapshot["trend"],
                        snapshot["vol_bucket"],
                        float(snapshot["confidence"]),
                        snapshot.get("breadth_20"),
                        json.dumps(snapshot.get("details", {}), ensure_ascii=False),
                        snapshot.get("computed_at") or utc_now(),
                        snapshot.get("task_id"),
                    ),
                )

        self._retry(_run)

    def save_bar(
        self,
        snapshot: dict[str, Any],
        alerts: list[dict[str, Any]],
        *,
        task_id: int | None = None,
    ) -> int:
        """单根 bar 的状态 + 预警在同一个事务内写入，返回新增预警条数。

        回放时每根 bar 只提交一次，避免两倍事务开销与锁竞争。
        """
        created_at = utc_now()

        def _run() -> int:
            with self._connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                try:
                    connection.execute(
                        """
                        INSERT INTO market_states
                            (trade_date, label, trend, vol_bucket, confidence, breadth_20, details, computed_at, task_id)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(trade_date) DO UPDATE SET
                            label = excluded.label,
                            trend = excluded.trend,
                            vol_bucket = excluded.vol_bucket,
                            confidence = excluded.confidence,
                            breadth_20 = excluded.breadth_20,
                            details = excluded.details,
                            computed_at = excluded.computed_at,
                            task_id = excluded.task_id
                        """,
                        (
                            snapshot["trade_date"],
                            snapshot["label"],
                            snapshot["trend"],
                            snapshot["vol_bucket"],
                            float(snapshot["confidence"]),
                            snapshot.get("breadth_20"),
                            json.dumps(snapshot.get("details", {}), ensure_ascii=False),
                            snapshot.get("computed_at") or created_at,
                            snapshot.get("task_id", task_id),
                        ),
                    )
                    before = connection.total_changes
                    if alerts:
                        connection.executemany(
                            """
                            INSERT OR IGNORE INTO alert_events
                                (trade_date, rule, level, scope, value, threshold, message, created_at, task_id)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            [
                                (
                                    alert["trade_date"],
                                    alert["rule"],
                                    alert["level"],
                                    alert["scope"],
                                    float(alert["value"]) if alert.get("value") is not None else None,
                                    float(alert["threshold"]) if alert.get("threshold") is not None else None,
                                    alert["message"],
                                    created_at,
                                    task_id,
                                )
                                for alert in alerts
                            ],
                        )
                    inserted = connection.total_changes - before
                    connection.execute("COMMIT")
                    return inserted
                except Exception:
                    try:
                        connection.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                    raise

        return self._retry(_run)

    def latest_state(self) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM market_states ORDER BY trade_date DESC LIMIT 1"
            ).fetchone()
        return self._state_row(row) if row else None

    def state_before(self, trade_date: str) -> dict[str, Any] | None:
        """取指定日期之前最近的一条状态（用于判断回放首根 bar 的状态切换）。"""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM market_states WHERE trade_date < ? ORDER BY trade_date DESC LIMIT 1",
                (trade_date,),
            ).fetchone()
        return self._state_row(row) if row else None

    def last_stable_state_before(self, trade_date: str) -> dict[str, Any] | None:
        """取指定日期之前最近的一条非 mixed 状态（状态切换以稳定状态为基准）。"""
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM market_states
                 WHERE trade_date < ? AND label <> 'mixed'
                 ORDER BY trade_date DESC LIMIT 1
                """,
                (trade_date,),
            ).fetchone()
        return self._state_row(row) if row else None

    def state_history(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM market_states ORDER BY trade_date DESC LIMIT ?", (max(1, limit),)
            ).fetchall()
        return [self._state_row(row) for row in rows]

    @staticmethod
    def _state_row(row: sqlite3.Row) -> dict[str, Any]:
        state = dict(row)
        state["details"] = _loads(state.get("details"), {})
        return state

    # ------------------------------------------------------------------ 预警
    def save_alerts(self, alerts: list[dict[str, Any]], *, task_id: int | None = None) -> int:
        """批量写入预警，返回实际新增条数（重复的 (scope, rule, date) 被忽略）。"""
        if not alerts:
            return 0
        created_at = utc_now()

        def _run() -> int:
            with self._connect() as connection:
                before = connection.total_changes
                connection.executemany(
                    """
                    INSERT OR IGNORE INTO alert_events
                        (trade_date, rule, level, scope, value, threshold, message, created_at, task_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            alert["trade_date"],
                            alert["rule"],
                            alert["level"],
                            alert["scope"],
                            float(alert["value"]) if alert.get("value") is not None else None,
                            float(alert["threshold"]) if alert.get("threshold") is not None else None,
                            alert["message"],
                            created_at,
                            task_id,
                        )
                        for alert in alerts
                    ],
                )
                return connection.total_changes - before

        return self._retry(_run)

    @staticmethod
    def _alert_where(
        *,
        trade_date: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        level: str | None = None,
        asset: str | None = None,
        rule: str | None = None,
    ) -> tuple[str, list[Any]]:
        clauses: list[str] = []
        values: list[Any] = []
        if trade_date:
            clauses.append("trade_date = ?")
            values.append(trade_date)
        if start_date:
            clauses.append("trade_date >= ?")
            values.append(start_date)
        if end_date:
            clauses.append("trade_date <= ?")
            values.append(end_date)
        if level:
            clauses.append("level = ?")
            values.append(level)
        if asset:
            clauses.append("scope = ?")
            values.append(asset)
        if rule:
            clauses.append("rule = ?")
            values.append(rule)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        return where, values

    def list_alerts(
        self,
        limit: int = 50,
        *,
        offset: int = 0,
        trade_date: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        level: str | None = None,
        asset: str | None = None,
        rule: str | None = None,
        order: str = "date",
    ) -> list[dict[str, Any]]:
        """按日期区间/级别/资产/规则过滤，支持分页与两种稳定排序。"""
        where, values = self._alert_where(
            trade_date=trade_date,
            start_date=start_date,
            end_date=end_date,
            level=level,
            asset=asset,
            rule=rule,
        )
        order_sql = ALERT_ORDERS.get(order, ALERT_ORDERS["date"])
        sql = f"SELECT * FROM alert_events {where} ORDER BY {order_sql} LIMIT ? OFFSET ?"
        values.extend([max(1, limit), max(0, offset)])
        with self._connect() as connection:
            rows = connection.execute(sql, values).fetchall()
        return [dict(row) for row in rows]

    def count_alerts(
        self,
        *,
        trade_date: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        level: str | None = None,
        asset: str | None = None,
        rule: str | None = None,
    ) -> int:
        """按与 ``list_alerts`` 相同的条件计数；无参数时为全库总数。"""
        where, values = self._alert_where(
            trade_date=trade_date,
            start_date=start_date,
            end_date=end_date,
            level=level,
            asset=asset,
            rule=rule,
        )
        with self._connect() as connection:
            row = connection.execute(
                f"SELECT COUNT(*) AS total FROM alert_events {where}", values
            ).fetchone()
        return int(row["total"]) if row else 0

    def alert_bounds(self) -> dict[str, str | None]:
        """库内最早/最晚有效日期（预警与状态两份落库表取并集）。"""
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT MIN(trade_date) AS min_date, MAX(trade_date) AS max_date
                  FROM (
                        SELECT trade_date FROM alert_events
                        UNION ALL
                        SELECT trade_date FROM market_states
                  )
                """
            ).fetchone()
        return {
            "min_date": row["min_date"] if row else None,
            "max_date": row["max_date"] if row else None,
        }

    def trading_dates(self, limit: int = 400) -> list[str]:
        """有数据的交易日（优先市场状态表的评估日），用于前端快捷区间计数。"""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT trade_date FROM market_states ORDER BY trade_date DESC LIMIT ?",
                (max(1, limit),),
            ).fetchall()
            if not rows:
                rows = connection.execute(
                    "SELECT DISTINCT trade_date FROM alert_events ORDER BY trade_date DESC LIMIT ?",
                    (max(1, limit),),
                ).fetchall()
        return [str(row["trade_date"]) for row in rows]

    def alert_summary(
        self,
        *,
        trade_date: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        level: str | None = None,
        asset: str | None = None,
        rule: str | None = None,
    ) -> dict[str, Any]:
        """当前筛选条件的服务端聚合；资产选项忽略 asset 过滤，避免选项自我收缩。"""
        where, values = self._alert_where(
            trade_date=trade_date,
            start_date=start_date,
            end_date=end_date,
            level=level,
            asset=asset,
            rule=rule,
        )
        base_where, base_values = self._alert_where(
            trade_date=trade_date,
            start_date=start_date,
            end_date=end_date,
        )
        with self._connect() as connection:
            totals = connection.execute(
                f"""
                SELECT COUNT(*) AS total,
                       COALESCE(SUM(CASE WHEN level = 'high' THEN 1 ELSE 0 END), 0) AS high,
                       COUNT(DISTINCT CASE WHEN scope <> 'MARKET' THEN scope END) AS assets,
                       COUNT(DISTINCT trade_date) AS days
                  FROM alert_events {where}
                """,
                values,
            ).fetchone()
            rule_rows = connection.execute(
                f"SELECT rule, COUNT(*) AS count FROM alert_events {where} GROUP BY rule",
                values,
            ).fetchall()
            asset_rows = connection.execute(
                f"""
                SELECT scope AS asset,
                       COUNT(*) AS count,
                       COALESCE(SUM(CASE WHEN level = 'high' THEN 1 ELSE 0 END), 0) AS high,
                       MAX(trade_date) AS latest_date
                  FROM alert_events {where + ' AND ' if where else 'WHERE '}scope <> 'MARKET'
                 GROUP BY scope
                 ORDER BY count DESC, high DESC, scope ASC
                """,
                values,
            ).fetchall()
            option_where = (
                f"{base_where} AND scope <> 'MARKET'"
                if base_where
                else "WHERE scope <> 'MARKET'"
            )
            option_rows = connection.execute(
                f"SELECT DISTINCT scope FROM alert_events {option_where} ORDER BY scope",
                base_values,
            ).fetchall()
            peak = connection.execute(
                f"""
                SELECT trade_date, COUNT(*) AS count
                  FROM alert_events {where}
                 GROUP BY trade_date
                 ORDER BY count DESC, trade_date DESC
                 LIMIT 1
                """,
                values,
            ).fetchone()

        total = int(totals["total"]) if totals else 0
        high = int(totals["high"]) if totals else 0
        return {
            "total": total,
            "high": high,
            "warning": max(0, total - high),
            "assets": int(totals["assets"]) if totals else 0,
            "asset_names": [str(row["scope"]) for row in option_rows],
            "days": int(totals["days"]) if totals else 0,
            "by_rule": {str(row["rule"]): int(row["count"]) for row in rule_rows},
            "top_assets": [
                {
                    "asset": str(row["asset"]),
                    "count": int(row["count"]),
                    "high": int(row["high"]),
                    "latest_date": row["latest_date"],
                }
                for row in asset_rows[:5]
            ],
            "peak_date": peak["trade_date"] if peak else None,
            "peak_count": int(peak["count"]) if peak else 0,
            "previous_total": self._previous_total(
                start_date=start_date,
                end_date=end_date,
                trade_date=trade_date,
                level=level,
                asset=asset,
                rule=rule,
            ),
        }

    def _previous_total(
        self,
        *,
        start_date: str | None,
        end_date: str | None,
        trade_date: str | None,
        level: str | None,
        asset: str | None,
        rule: str | None,
    ) -> int | None:
        """前一等长区间的事件数；基准区间超出库内最早日期时返回 None（不虚报基准）。"""
        if trade_date:
            start_date = end_date = trade_date
            trade_date = None
        if not start_date or not end_date:
            return None
        start = datetime.strptime(start_date, "%Y-%m-%d").date()
        end = datetime.strptime(end_date, "%Y-%m-%d").date()
        length = (end - start).days + 1
        previous_end = start - timedelta(days=1)
        previous_start = previous_end - timedelta(days=length - 1)
        bounds = self.alert_bounds()
        earliest = bounds.get("min_date")
        if not earliest or previous_start.isoformat() < earliest:
            return None
        return self.count_alerts(
            trade_date=trade_date,
            start_date=previous_start.isoformat(),
            end_date=previous_end.isoformat(),
            level=level,
            asset=asset,
            rule=rule,
        )

    def purge_tasks(self) -> None:
        """清空任务表（测试与演示清理用）。"""
        with self._connect() as connection:
            connection.execute("DELETE FROM pipeline_tasks")
