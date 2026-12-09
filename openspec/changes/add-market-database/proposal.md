# Proposal: add-market-database

- Change ID：`add-market-database`
- 状态：Draft
- 规格范围：`market-database`

## Why

比赛培训 PPT 第 34 页明确要求「每一个文件的内容都必须落进数据库且在看板中展示」。当前 39 个全球资产行情 CSV 与 Wind 代码对照表由 `MarketDataRepository` 直接读取文件系统，未落入数据库，不满足硬性验收要求。需将市场行情数据完整入库，并让 Repository 改为读取 SQLite。

## What Changes

- 新增市场行情 SQLite 数据库 `data/.market-index/market.db`，含资产元数据、Wind 代码对照、时序数据、导入记录四类表。
- 新增幂等导入脚本，将 39 个资产 CSV 与代码对照表完整导入。
- 改造 `MarketDataRepository` 数据访问层，由读 CSV 改为读 SQLite。
- 保持 `MarketService`、`api.py` 的 `/api/v1/market/*` 响应协议及前端行为完全兼容。

## Impact

- 新增规格：[specs/market-database/spec.md](specs/market-database/spec.md)。
- 技术设计：[design.md](design.md)。
- 实施清单：[tasks.md](tasks.md)。
- 影响代码：`backend/app/config.py`、`market_repository.py`、`scripts/import_market.py`、`main.py`，及测试。
- 不修改原始 CSV、不修改其他数据库、不修改前端。

## Assumptions and Risks

- 沿用现有 SQLite 技术方案，不引入 MySQL/ClickHouse 等新依赖。
- 国债收益率字段为 `yield`（单位百分数），价格字段为 `close`，入库时通过 `field_type` 明确区分，不将收益率当作价格。
- 代码对照表含 1 条「全球高收益债」`status=缺失`、无 CSV 文件，仅入库元数据，不导入时序数据。

## Success Criteria

- 39 个资产行情文件全部入库，Wind 代码对照完整入库。
- 重复执行导入不产生重复记录。
- `MarketDataRepository` 正式读 SQLite，`/api/v1/market/*` 响应兼容。
- 新增测试与全量后端 pytest 通过。
- CSV 旧数据源与 SQLite 新数据源查询结果一致。

## Out of Scope

- 新闻、指标、日历、Twitter、公众号、期货等其他数据源。
- 前端页面改动。
- 行情数据的模型/因子分析。
