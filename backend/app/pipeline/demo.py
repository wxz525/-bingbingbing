"""可复现的演示行情：确定性合成 6 条日频序列，写入既有 market.db。

设计要点：
- 使用固定随机种子，任何人执行得到完全相同的价格路径与状态/预警结果；
- 资产名统一 ``DEMO-`` 前缀，``asset_meta.status`` 写为 ``demo``，
  因此不会出现在既有 ``/api/v1/market/assets`` 列表里，不污染真实行情展示；
- 价格路径包含「上行低波 → 上行高波 → 下行高波（含单日跳空）→ 震荡低波」
  四段，可稳定触发 PRICE_MOVE / VOL_SPIKE / DRAWDOWN / STATE_SHIFT 四类预警。

用法（容器内）：
    docker compose exec backend python -m app.pipeline.demo
    docker compose exec backend python -m app.pipeline.demo --clean
"""
from __future__ import annotations

import argparse
import logging
import random
import sqlite3
from collections.abc import Sequence
from datetime import date, timedelta
from pathlib import Path

from app.market_repository import MarketDataRepository

logger = logging.getLogger(__name__)

DEMO_PREFIX = "DEMO-"
DEMO_ASSETS: tuple[str, ...] = (
    "DEMO-大盘价值",
    "DEMO-科技成长",
    "DEMO-小盘成长",
    "DEMO-港股宽基",
    "DEMO-美股科技",
    "DEMO-黄金避险",
)
# (beta, idio 波动倍数)：与市场因子叠加后仍保持同向趋势，便于形成 4/6 以上的状态共识
ASSET_PROFILE: dict[str, tuple[float, float]] = {
    "DEMO-大盘价值": (0.90, 0.18),
    "DEMO-科技成长": (1.20, 0.20),
    "DEMO-小盘成长": (1.10, 0.18),
    "DEMO-港股宽基": (1.00, 0.18),
    "DEMO-美股科技": (1.05, 0.18),
    "DEMO-黄金避险": (0.70, 0.18),
}
# (起始下标, 结束下标, 日漂移, 市场因子日波动)
# 最后 120 根 bar（回放窗口）覆盖：上行低波 → 上行高波 → 下行高波 → 震荡低波，
# 前 240 根用于波动率分位与均线的历史热身；各阶段波动率差异明显，
# 保证核心资产在多数交易日能形成 ≥4/6 的趋势与波动共识。
PHASES: tuple[tuple[int, int, float, float], ...] = (
    (0, 240, 0.0015, 0.0045),   # 热身：温和上行 · 低波动
    (240, 300, 0.0030, 0.0035),  # 上行 · 低波动
    (300, 340, 0.0060, 0.0120),  # 上行 · 高波动（约 3 倍于历史波动）
    (340, 378, -0.0100, 0.0160),  # 下行 · 高波动
    (378, 400, 0.0000, 0.0035),  # 震荡 · 低波动
)
SHOCK_DAYS: dict[int, float] = {345: -0.060, 365: -0.055, 392: 0.040}
SEED = 20260430


def trading_days(count: int, end: date = date(2026, 4, 30)) -> list[str]:
    days: list[str] = []
    cursor = end
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor.isoformat())
        cursor -= timedelta(days=1)
    return list(reversed(days))


def _phase(index: int) -> tuple[float, float]:
    for start, stop, drift, vol in PHASES:
        if start <= index < stop:
            return drift, vol
    drift, vol = PHASES[-1][2], PHASES[-1][3]
    return drift, vol


def generate_series(asset: str, days: int = 400) -> list[float]:
    """按固定种子生成资产价格路径（起点 100）。"""
    beta, idio_scale = ASSET_PROFILE[asset]
    rng = random.Random(f"{SEED}:{asset}")
    price = 100.0
    prices: list[float] = []
    for index in range(days):
        drift, market_vol = _phase(index)
        shock = SHOCK_DAYS.get(index, 0.0)
        daily = drift * beta + rng.gauss(0.0, market_vol) * beta + rng.gauss(0.0, market_vol * idio_scale)
        daily += shock
        price *= max(0.5, 1.0 + daily)
        prices.append(round(price, 4))
    return prices


def _connect(db_path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(db_path, timeout=10.0)
    connection.execute("PRAGMA busy_timeout = 10000")
    return connection


def seed_demo_data(db_path: Path, *, days: int = 400) -> dict[str, object]:
    """写入（或覆盖）演示资产，返回写入摘要。"""
    if days < 200:
        raise ValueError("演示数据至少需要 200 个交易日，才能覆盖 120 个波动率观测")
    path = Path(db_path)
    MarketDataRepository(path).init_schema()
    dates = trading_days(days)
    total_rows = 0
    connection = _connect(path)
    try:
        for asset in DEMO_ASSETS:
            prices = generate_series(asset, days)
            connection.execute(
                """
                INSERT INTO asset_meta
                    (name, category, field_type, trading_calendar, start_date, end_date, row_count, status, remark)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    category = excluded.category,
                    field_type = excluded.field_type,
                    start_date = excluded.start_date,
                    end_date = excluded.end_date,
                    row_count = excluded.row_count,
                    status = excluded.status,
                    remark = excluded.remark
                """,
                (
                    asset,
                    "演示数据",
                    "close",
                    "SSE",
                    dates[0],
                    dates[-1],
                    len(dates),
                    "demo",
                    "由 app.pipeline.demo 生成，可用 --clean 清理",
                ),
            )
            connection.execute("DELETE FROM market_series WHERE asset_name = ?", (asset,))
            connection.executemany(
                "INSERT INTO market_series (asset_name, trade_date, value, field_type) VALUES (?, ?, ?, ?)",
                [(asset, trade_date, price, "close") for trade_date, price in zip(dates, prices)],
            )
            total_rows += len(dates)
        connection.commit()
    finally:
        connection.close()
    logger.info("演示数据写入完成：%d 个资产 / %d 行 / %s ~ %s", len(DEMO_ASSETS), total_rows, dates[0], dates[-1])
    return {
        "assets": list(DEMO_ASSETS),
        "rows": total_rows,
        "start_date": dates[0],
        "end_date": dates[-1],
        "seed": SEED,
    }


def purge_demo_data(db_path: Path) -> dict[str, int]:
    path = Path(db_path)
    if not path.exists():
        return {"assets": 0, "rows": 0}
    connection = _connect(path)
    try:
        rows = connection.execute(
            "SELECT COUNT(*) FROM market_series WHERE asset_name LIKE ?", (f"{DEMO_PREFIX}%",)
        ).fetchone()[0]
        assets = connection.execute(
            "SELECT COUNT(*) FROM asset_meta WHERE name LIKE ?", (f"{DEMO_PREFIX}%",)
        ).fetchone()[0]
        connection.execute("DELETE FROM market_series WHERE asset_name LIKE ?", (f"{DEMO_PREFIX}%",))
        connection.execute("DELETE FROM wind_code_mapping WHERE name LIKE ?", (f"{DEMO_PREFIX}%",))
        connection.execute("DELETE FROM asset_meta WHERE name LIKE ?", (f"{DEMO_PREFIX}%",))
        connection.commit()
    finally:
        connection.close()
    logger.info("演示数据已清理：%d 个资产 / %d 行", assets, rows)
    return {"assets": int(assets), "rows": int(rows)}


def demo_stats(db_path: Path) -> dict[str, object]:
    """演示数据的描述性统计，用于核对可复现性。"""
    path = Path(db_path)
    assets = {}
    connection = _connect(path)
    try:
        for asset in DEMO_ASSETS:
            row = connection.execute(
                "SELECT COUNT(*) AS rows, MIN(trade_date) AS start_date, MAX(trade_date) AS end_date "
                "FROM market_series WHERE asset_name = ?",
                (asset,),
            ).fetchone()
            assets[asset] = {"rows": int(row[0]), "start_date": row[1], "end_date": row[2]}
    finally:
        connection.close()
    return {"db": str(path), "assets": assets}


def main(argv: Sequence[str] | None = None) -> int:
    from app.config import get_settings

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description="生成/清理市场状态流水线的演示行情")
    parser.add_argument("--db", default=None, help="market.db 路径，默认取 MARKET_DB_PATH 配置")
    parser.add_argument("--days", type=int, default=400, help="生成的交易日数量（默认 400）")
    parser.add_argument("--clean", action="store_true", help="仅清理 DEMO- 前缀的资产")
    arguments = parser.parse_args(list(argv) if argv is not None else None)
    db_path = Path(arguments.db) if arguments.db else get_settings().market_db_path
    if arguments.clean:
        print(purge_demo_data(db_path))
        return 0
    summary = seed_demo_data(db_path, days=arguments.days)
    print(summary)
    print(demo_stats(db_path)["assets"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
