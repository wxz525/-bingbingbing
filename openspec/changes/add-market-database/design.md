# Design: add-market-database

## 1. 数据库

路径：`data/.market-index/market.db`（通过 config `market_db_path` 解析，沿用 `_resolve_db_path` 约定）。

### 表结构

```sql
-- 资产元数据表（含交易日历、起始/结束、条数、状态、备注）
CREATE TABLE asset_meta (
    name             TEXT PRIMARY KEY,
    category         TEXT NOT NULL,
    field_type       TEXT NOT NULL,          -- close / yield
    trading_calendar TEXT,
    start_date       TEXT,
    end_date         TEXT,
    row_count        INTEGER,
    status           TEXT NOT NULL DEFAULT 'ok',  -- ok / 缺失
    remark           TEXT
);

-- Wind 代码对照表（完整保留 Wind 代码）
CREATE TABLE wind_code_mapping (
    name      TEXT PRIMARY KEY,
    wind_code TEXT
);

-- 市场历史时序数据表（asset_name + trade_date 唯一）
CREATE TABLE market_series (
    asset_name TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    value      REAL NOT NULL,
    field_type TEXT NOT NULL,                -- close / yield（冗余，便于区分）
    PRIMARY KEY (asset_name, trade_date)
);
CREATE INDEX idx_market_series_date ON market_series(trade_date);

-- 数据导入记录表（原始文件哈希与统计）
CREATE TABLE import_log (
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
```

## 2. Repository 改造

`MarketDataRepository.__init__(db_path)` 改为接收 SQLite 路径，保持公开方法返回结构不变：

- `list_assets()` 返回 `[{name, category, wind_code, field, start_date, end_date, row_count}]`，其中 `field` 由 `field_type` 映射（SQL `field_type AS field`）。
- `get_series(name)` 返回 `[(trade_date, value), ...]` 或 `None`（资产不存在）。

`MarketService` 无需改动，仅依赖 `list_assets` 与 `get_series`。

## 3. 导入幂等

- 逐文件计算 SHA-256 哈希，写入 `import_log`。
- `asset_meta` / `wind_code_mapping` 用 `INSERT ... ON CONFLICT(name) DO UPDATE`。
- `market_series` 用 `INSERT ... ON CONFLICT(asset_name, trade_date) DO UPDATE`。
- 整体在事务内提交，失败回滚；非法/无法解析记录计入 skipped 并保留样例，不静默丢弃。
