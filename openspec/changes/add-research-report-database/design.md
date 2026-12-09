# Design: add-research-report-database

## 1. 数据库

路径：`data/.reports-index/reports.db`（通过 config `reports_db_path` 解析）。

### 表结构

```sql
-- 研报正文与元数据
CREATE TABLE research_reports (
    report_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,          -- 文件名（含 .md），现有 API 标识
    relative_path TEXT NOT NULL UNIQUE,   -- 相对路径（唯一约束）
    title         TEXT,
    report_date   TEXT,                   -- YYYY-MM-DD 或 NULL
    institution   TEXT,                   -- 机构（脱敏）
    content       TEXT NOT NULL,          -- 完整 Markdown 正文
    content_hash  TEXT NOT NULL,          -- 原始文件 SHA-256
    file_size     INTEGER,
    encoding      TEXT,
    topics        TEXT,                   -- JSON 数组
    market_level  TEXT,
    sentiment     TEXT,
    imported_at   TEXT
);
CREATE INDEX idx_reports_date ON research_reports(report_date);
CREATE INDEX idx_reports_name ON research_reports(name);

-- 导入记录（与业务数据分离）
CREATE TABLE import_log (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    source_file    TEXT NOT NULL,
    file_hash      TEXT NOT NULL,
    raw_count      INTEGER DEFAULT 0,
    valid_count    INTEGER DEFAULT 0,
    imported_count INTEGER DEFAULT 0,
    skipped_count  INTEGER DEFAULT 0,
    started_at     TEXT,
    finished_at    TEXT,
    status         TEXT DEFAULT 'success'
);
```

## 2. 文件名解析（复用现有规则）

`_SUMMARY_NAME_PATTERN = ^(\d{4}-\d{2}-\d{2})-(.+)$`：日期 + rest；`rest.split("-", 1)` 得机构与标题。无法解析时 `report_date`/`institution` 置 NULL，不编造。

## 3. Repository 改造

`SummaryRepository.__init__(db_path)` 改为接收 SQLite 路径，公开方法返回结构不变：

- `list_summaries(...)` 返回 `(rows, total)`，row 含 `name/date/institution/title/topics/market_level/sentiment`。
- `items_matching(...)` 返回 `list[dict]`。
- `get_summary(name)` 返回 `dict | None`（含 `content`）。

`NewsService` 无需改动。数据库缺失时明确报错（初始化提示），不回退读文件。

## 4. 导入幂等

- 逐文件计算 SHA-256 写入 `import_log`。
- `research_reports` 以 `relative_path` 唯一，`INSERT ... ON CONFLICT(relative_path) DO UPDATE`（更新 content/content_hash/元数据）。
- 整体事务提交，失败回滚；不静默跳过文件，异常记录明确。
