import sqlite3
from pathlib import Path


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS asset_meta (
    name             TEXT PRIMARY KEY,
    category         TEXT NOT NULL,
    field_type       TEXT NOT NULL,
    trading_calendar TEXT,
    start_date       TEXT,
    end_date         TEXT,
    row_count        INTEGER,
    status           TEXT NOT NULL DEFAULT 'ok',
    remark           TEXT
);

CREATE TABLE IF NOT EXISTS wind_code_mapping (
    name      TEXT PRIMARY KEY,
    wind_code TEXT,
    FOREIGN KEY (name) REFERENCES asset_meta(name)
);

CREATE TABLE IF NOT EXISTS market_series (
    asset_name TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    value      REAL NOT NULL,
    field_type TEXT NOT NULL,
    PRIMARY KEY (asset_name, trade_date),
    FOREIGN KEY (asset_name) REFERENCES asset_meta(name)
);

CREATE INDEX IF NOT EXISTS idx_market_series_date ON market_series(trade_date);

CREATE TABLE IF NOT EXISTS import_log (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    source_file    TEXT NOT NULL,
    file_hash      TEXT NOT NULL,
    raw_count      INTEGER NOT NULL DEFAULT 0,
    valid_count    INTEGER NOT NULL DEFAULT 0,
    imported_count INTEGER NOT NULL DEFAULT 0,
    skipped_count  INTEGER NOT NULL DEFAULT 0,
    started_at     TEXT,
    finished_at    TEXT,
    status         TEXT NOT NULL DEFAULT 'success'
);
"""


class MarketDataRepository:
    """从 SQLite 数据库读取资产元数据与时间序列（只读）。"""

    def __init__(self, db_path: Path) -> None:
        self._db_path = Path(db_path)

    @property
    def db_path(self) -> Path:
        return self._db_path

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def init_schema(self) -> None:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)

    def list_assets(self) -> list[dict[str, object]]:
        if not self._db_path.exists():
            return []
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT m.name, m.category, m.field_type AS field,
                       m.start_date, m.end_date, m.row_count, m.trading_calendar, w.wind_code
                FROM asset_meta m
                LEFT JOIN wind_code_mapping w ON w.name = m.name
                WHERE m.status = 'ok'
                ORDER BY m.name
                """
            ).fetchall()

        assets: list[dict[str, object]] = []
        for row in rows:
            item = dict(row)
            if not item.get("wind_code"):
                item["wind_code"] = None
            assets.append(item)
        return assets

    def get_series(self, name: str) -> list[tuple[str, float]] | None:
        if not self._db_path.exists():
            return None
        with self._connect() as conn:
            asset = conn.execute(
                "SELECT 1 FROM asset_meta WHERE name = ? AND status = 'ok'", (name,)
            ).fetchone()
            if asset is None:
                return None
            rows = conn.execute(
                "SELECT trade_date, value FROM market_series WHERE asset_name = ? ORDER BY trade_date",
                (name,),
            ).fetchall()
        return [(row["trade_date"], row["value"]) for row in rows]

    def count(self) -> int:
        if not self._db_path.exists():
            return 0
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS c FROM market_series").fetchone()
        return int(row["c"])

    def check_integrity(self) -> dict[str, int]:
        result = {
            "asset_count": 0,
            "total_rows": 0,
            "dup_series": 0,
            "null_value": 0,
            "orphan_series": 0,
        }
        if not self._db_path.exists():
            return result
        with self._connect() as conn:
            result["asset_count"] = int(
                conn.execute("SELECT COUNT(*) FROM asset_meta WHERE status = 'ok'").fetchone()[0]
            )
            result["total_rows"] = int(
                conn.execute("SELECT COUNT(*) FROM market_series").fetchone()[0]
            )
            result["dup_series"] = int(
                conn.execute(
                    """
                    SELECT COUNT(*) FROM (
                        SELECT asset_name, trade_date FROM market_series
                        GROUP BY asset_name, trade_date HAVING COUNT(*) > 1
                    )
                    """
                ).fetchone()[0]
            )
            result["null_value"] = int(
                conn.execute("SELECT COUNT(*) FROM market_series WHERE value IS NULL").fetchone()[0]
            )
            result["orphan_series"] = int(
                conn.execute(
                    """
                    SELECT COUNT(*) FROM market_series s
                    LEFT JOIN asset_meta m ON m.name = s.asset_name
                    WHERE m.name IS NULL
                    """
                ).fetchone()[0]
            )
        return result
