#!/bin/sh
# =============================================================================
# ClickHouse 数仓初始化（受保护）
# -----------------------------------------------------------------------------
# data-etl/sql/02_clickhouse_ddl.sql 使用 DROP TABLE IF EXISTS，属于“重建式”脚本。
# 默认仅在目标表不存在时执行；已有表则跳过，需显式 ALLOW_REINIT=1 才重建。
# 依赖：clickhouse-client（clickhouse/clickhouse-server 镜像自带）
# =============================================================================
set -eu

host="${CLICKHOUSE_HOST:-clickhouse}"
port="${CLICKHOUSE_PORT:-9000}"
user="${CLICKHOUSE_USER:-default}"
password="${CLICKHOUSE_PASSWORD:-}"
database="${CLICKHOUSE_DATABASE:-gy_dw}"
sql_file="${CLICKHOUSE_DDL_FILE:-/sql/02_clickhouse_ddl.sql}"

ch() {
  clickhouse-client --host "$host" --port "$port" --user "$user" --password "$password" "$@"
}

exists="$(ch --query "EXISTS TABLE ${database}.ods_market_price" 2>/dev/null || echo 0)"

if [ "$exists" != "0" ] && [ "${ALLOW_REINIT:-0}" != "1" ]; then
  echo "[ch-init] 已存在 ${database}.ods_market_price，跳过建表（DDL 含 DROP TABLE，避免误删数据）。"
  echo "[ch-init] 确认要重建时执行：ALLOW_REINIT=1 docker compose --profile init run --rm clickhouse-init"
  exit 0
fi

if [ "$exists" != "0" ]; then
  echo "[ch-init] ALLOW_REINIT=1：执行重建式 DDL，${database} 下同名表会被 DROP 后新建。"
fi

echo "[ch-init] 执行 ${sql_file}"
ch --multiquery < "$sql_file"
echo "[ch-init] ClickHouse 初始化完成"
