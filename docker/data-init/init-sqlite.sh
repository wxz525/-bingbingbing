#!/bin/sh
# =============================================================================
# SQLite 索引初始化：把 data/ 下的原始表格导入 backend 使用的 7 个索引库。
# -----------------------------------------------------------------------------
# 不执行时，市场行情 / 指标 / 日历 / 公众号 / Twitter / 期货 / 研报接口会返回空或 500（库内无表）。
# 所有导入脚本都使用 ON CONFLICT / INSERT OR IGNORE，可重复执行（幂等）。
# 目标路径与 backend 容器中的 *_DB_PATH 保持一致（默认 /app/cache/*.db）。
# =============================================================================
set -eu

DATA_DIR="${DATA_DIR:-/app/data}"
MARKET_DB_PATH="${MARKET_DB_PATH:-/app/cache/market.db}"
INDICATOR_DB_PATH="${INDICATOR_DB_PATH:-/app/cache/indicator.db}"
CALENDAR_DB_PATH="${CALENDAR_DB_PATH:-/app/cache/calendar.db}"
TWITTER_DB_PATH="${TWITTER_DB_PATH:-/app/cache/twitter.db}"
WECHAT_DB_PATH="${WECHAT_DB_PATH:-/app/cache/wechat.db}"
FUTURES_DB_PATH="${FUTURES_DB_PATH:-/app/cache/futures.db}"
REPORTS_DB_PATH="${REPORTS_DB_PATH:-/app/cache/reports.db}"

if [ ! -d "$DATA_DIR" ]; then
  echo "[data-init] 数据目录不存在：$DATA_DIR（检查 .env 的 DATA_HOST_DIR）" >&2
  exit 1
fi

echo "[data-init] 数据目录：$DATA_DIR"

echo "[data-init] 1/7 市场行情 -> $MARKET_DB_PATH"
python -m app.scripts.import_market --db "$MARKET_DB_PATH" --data-dir "$DATA_DIR/目标资产价格变量"

echo "[data-init] 2/7 宏观指标 -> $INDICATOR_DB_PATH"
python -m app.scripts.import_indicators --db "$INDICATOR_DB_PATH" --excel "$DATA_DIR/指标集1_数据.xlsx"

echo "[data-init] 3/7 经济日历 -> $CALENDAR_DB_PATH"
python -m app.scripts.import_calendar --db "$CALENDAR_DB_PATH" --excel "$DATA_DIR/日历数据.xlsx"

echo "[data-init] 4/7 公众号文章 -> $WECHAT_DB_PATH"
python -m app.scripts.import_wechat --db "$WECHAT_DB_PATH" --excel "$DATA_DIR/公众号.xlsx"

echo "[data-init] 5/7 商品期货成交额 -> $FUTURES_DB_PATH"
python -m app.scripts.import_futures_turnover --db "$FUTURES_DB_PATH" --excel "$DATA_DIR/商品期货日成交额.xlsx"

echo "[data-init] 6/7 Twitter/科技资讯 -> $TWITTER_DB_PATH"
python -m app.scripts.import_twitter --db "$TWITTER_DB_PATH" --csv "$DATA_DIR/科技.csv"

echo "[data-init] 7/7 全球资金研报 -> $REPORTS_DB_PATH"
python -m app.scripts.import_reports --db "$REPORTS_DB_PATH" --data-dir "$DATA_DIR/全球资金信息摘要"

echo "[data-init] 全部完成"
