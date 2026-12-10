"""数据接入：从 market.db 读取多资产日频行情序列。

复用既有行情索引库（与 ``/api/v1/market/*`` 同一份 SQLite），不新建数据源；
数据库以只读 URI 打开，避免与行情接口、data-init 写入互相阻塞。
"""
from __future__ import annotations

import bisect
import logging
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)


class PipelineDataError(RuntimeError):
    """行情数据不可用：库文件缺失、表不存在或资产无数据。"""


@dataclass(frozen=True)
class AssetBars:
    name: str
    dates: tuple[str, ...]
    values: tuple[float, ...]

    def __len__(self) -> int:
        return len(self.dates)


def _connect_readonly(db_path: Path) -> sqlite3.Connection:
    if not db_path.exists():
        raise PipelineDataError(f"行情库不存在：{db_path}")
    uri = db_path.resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=10.0)
    connection.row_factory = sqlite3.Row
    return connection


def known_assets(db_path: Path) -> list[str]:
    connection = _connect_readonly(Path(db_path))
    try:
        rows = connection.execute("SELECT name FROM asset_meta ORDER BY name").fetchall()
    except sqlite3.DatabaseError as exc:
        raise PipelineDataError(f"读取资产清单失败：{exc}") from exc
    finally:
        connection.close()
    return [str(row["name"]) for row in rows]


def load_asset_bars(
    db_path: Path,
    assets: Iterable[str],
    *,
    limit: int | None = None,
) -> dict[str, AssetBars]:
    """读取资产的最近 ``limit`` 根日线（按日期升序）；无数据的资产不会出现在结果中。"""
    connection = _connect_readonly(Path(db_path))
    loaded: dict[str, AssetBars] = {}
    try:
        for name in assets:
            sql = "SELECT trade_date, value FROM market_series WHERE asset_name = ? ORDER BY trade_date DESC"
            params: list[object] = [name]
            if limit is not None:
                sql += " LIMIT ?"
                params.append(max(1, int(limit)))
            try:
                rows = connection.execute(sql, params).fetchall()
            except sqlite3.DatabaseError as exc:
                raise PipelineDataError(f"读取行情序列失败（{name}）：{exc}") from exc
            if not rows:
                logger.warning("资产无行情数据，跳过：%s", name)
                continue
            ordered = list(reversed(rows))
            loaded[name] = AssetBars(
                name=name,
                dates=tuple(str(row["trade_date"]) for row in ordered),
                values=tuple(float(row["value"]) for row in ordered),
            )
    finally:
        connection.close()
    if not loaded:
        raise PipelineDataError("指定的资产在行情库中均无数据")
    logger.info("读取行情完成：%d 个资产，最新日期 %s", len(loaded), max(bar.dates[-1] for bar in loaded.values()))
    return loaded


def union_dates(bars: dict[str, AssetBars]) -> list[str]:
    dates: set[str] = set()
    for item in bars.values():
        dates.update(item.dates)
    return sorted(dates)


def prices_until(bars: AssetBars, as_of: str) -> list[float]:
    """截取 ``trade_date <= as_of`` 的收盘价（不包含未来数据）。"""
    index = bisect.bisect_right(bars.dates, as_of)
    return list(bars.values[:index])


def describe(bars: dict[str, AssetBars]) -> dict[str, dict[str, object]]:
    return {
        name: {
            "rows": len(item),
            "first_date": item.dates[0],
            "last_date": item.dates[-1],
            "first_value": item.values[0],
            "last_value": item.values[-1],
        }
        for name, item in bars.items()
    }


def slice_dates(dates: Sequence[str], bars: int) -> list[str]:
    if bars <= 0:
        raise ValueError("bars 必须为正整数")
    return list(dates[-bars:])
