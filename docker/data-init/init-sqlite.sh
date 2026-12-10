#!/bin/sh
# =============================================================================
# SQLite 索引初始化：把 data/ 下的原始表格导入 backend 使用的 7 个索引库。
# -----------------------------------------------------------------------------
# 不执行时，市场行情 / 指标 / 日历 / 公众号 / Twitter / 期货 / 研报接口会返回空或 500（库内无表）。
# 所有导入脚本都使用 ON CONFLICT / INSERT OR IGNORE，可重复执行（幂等）。
# 目标路径与 backend 容器中的 *_DB_PATH 保持一致（默认 /app/cache/*.db）。
#
# 单个数据源失败不会中断其余步骤，结束时汇总失败项并以非 0 退出码提示。
# Docker Desktop 的 Windows 绑定挂载在目录内存在超过 255 字节的文件名时，目录枚举会返回
# EIO 并只暴露部分文件；研报导入会自动改用 summaries_tags.json 的文件名清单补齐，
# 仅文件名超过 255 字节（Linux NAME_MAX）的个别文件无法读取，会打印跳过项。
# 设置 SKIP_REPORTS=1 可跳过研报索引。
# =============================================================================
set -u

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
FAILED=""

run_step() {
  label="$1"
  shift
  echo "[data-init] $label"
  if ! "$@"; then
    echo "[data-init] 失败：$label" >&2
    FAILED="$FAILED
  - $label"
  fi
}

run_step "1/7 市场行情 -> $MARKET_DB_PATH" \
  python -m app.scripts.import_market --db "$MARKET_DB_PATH" --data-dir "$DATA_DIR/目标资产价格变量"

run_step "2/7 宏观指标 -> $INDICATOR_DB_PATH" \
  python -m app.scripts.import_indicators --db "$INDICATOR_DB_PATH" --excel "$DATA_DIR/指标集1_数据.xlsx"

run_step "3/7 经济日历 -> $CALENDAR_DB_PATH" \
  python -m app.scripts.import_calendar --db "$CALENDAR_DB_PATH" --excel "$DATA_DIR/日历数据.xlsx"

run_step "4/7 公众号文章 -> $WECHAT_DB_PATH" \
  python -m app.scripts.import_wechat --db "$WECHAT_DB_PATH" --excel "$DATA_DIR/公众号.xlsx"

run_step "5/7 商品期货成交额 -> $FUTURES_DB_PATH" \
  python -m app.scripts.import_futures_turnover --db "$FUTURES_DB_PATH" --excel "$DATA_DIR/商品期货日成交额.xlsx"

run_step "6/7 Twitter/科技资讯 -> $TWITTER_DB_PATH" \
  python -m app.scripts.import_twitter --db "$TWITTER_DB_PATH" --csv "$DATA_DIR/科技.csv"

if [ "${SKIP_REPORTS:-0}" = "1" ]; then
  echo "[data-init] 7/7 全球资金研报：已按 SKIP_REPORTS=1 跳过"
else
  run_step "7/7 全球资金研报 -> $REPORTS_DB_PATH" \
    python -m app.scripts.import_reports --db "$REPORTS_DB_PATH" --data-dir "$DATA_DIR/全球资金信息摘要"
fi

if [ -n "$FAILED" ]; then
  echo "[data-init] 以下步骤失败，其余索引已成功导入：$FAILED" >&2
  exit 1
fi

echo "[data-init] 全部完成"
