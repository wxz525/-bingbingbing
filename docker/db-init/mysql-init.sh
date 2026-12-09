#!/bin/sh
# =============================================================================
# MySQL 元数据库初始化（受保护）
# -----------------------------------------------------------------------------
# data-etl/sql/01_mysql_ddl.sql 使用 DROP TABLE IF EXISTS，属于“重建式”脚本。
# 为避免误删已有数据，本脚本默认只在目标表不存在时执行 DDL：
#   已有表 -> 跳过并退出 0
#   确需重建 -> ALLOW_REINIT=1 docker compose --profile init run --rm db-init
# 依赖：mysql 客户端（mysql:8.0 镜像自带）
# =============================================================================
set -eu

host="${MYSQL_HOST:-mysql}"
port="${MYSQL_PORT:-3306}"
user="${MYSQL_USER:-root}"
password="${MYSQL_PASSWORD:?MYSQL_PASSWORD 未设置，请先配置 .env}"
database="${MYSQL_DATABASE:-gy_meta}"
sql_file="${MYSQL_DDL_FILE:-/sql/01_mysql_ddl.sql}"

query() {
  mysql --protocol=TCP -h "$host" -P "$port" -u "$user" -p"$password" -N -B "$@"
}

exists="$(query -e "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='${database}' AND table_name='dim_asset';" 2>/dev/null || echo 0)"

if [ "$exists" != "0" ] && [ "${ALLOW_REINIT:-0}" != "1" ]; then
  echo "[db-init] 已存在 ${database}.dim_asset，跳过建表（DDL 含 DROP TABLE，避免误删数据）。"
  echo "[db-init] 确认要重建时执行：ALLOW_REINIT=1 docker compose --profile init run --rm db-init"
  exit 0
fi

if [ "$exists" != "0" ]; then
  echo "[db-init] ALLOW_REINIT=1：执行重建式 DDL，${database} 下同名表会被 DROP 后新建。"
fi

echo "[db-init] 执行 ${sql_file}"
query < "$sql_file"
echo "[db-init] MySQL 初始化完成"
