# Proposal: add-research-report-database

- Change ID：`add-research-report-database`
- 状态：Draft
- 规格范围：`research-report-database`

## Why

比赛培训 PPT 第 34 页要求「每一个文件的内容都必须落进数据库且在看板中展示」。当前 `全球资金信息摘要` 目录的 1000 篇 Markdown 研报由 `SummaryRepository` 直接 glob 读取文件系统，未落入数据库，不满足硬性验收要求。

## What Changes

- 新增研报 SQLite 数据库 `data/.reports-index/reports.db`，含研报正文表与导入记录表。
- 新增幂等导入脚本，将全部 Markdown 研报完整导入（保留原始正文、文件名、相对路径、哈希）。
- 改造 `SummaryRepository` 数据访问层，由读文件改为读 SQLite。
- 保持 `NewsService`、`api.py` 的 `/api/v1/news/summaries` 系列响应协议及前端行为完全兼容。

## Impact

- 新增规格：[specs/research-report-database/spec.md](specs/research-report-database/spec.md)。
- 技术设计：[design.md](design.md)。
- 实施清单：[tasks.md](tasks.md)。
- 影响代码：`backend/app/config.py`、`news_repository.py`（SummaryRepository）、`scripts/import_reports.py`、`main.py`，及测试。
- 不修改原始 Markdown 文件、不修改 P0-1 市场行情数据库、不修改其他数据库、不修改前端。

## Assumptions and Risks

- 沿用现有 SQLite 技术方案，不引入新中间件。
- 研报文件名遵循 `YYYY-MM-DD-机构-标题.md` 规则，日期/机构/标题从文件名解析；无法解析时置空，不编造。
- 不使用大模型改写或压缩原始正文，完整保留 Markdown 原文。

## Success Criteria

- 全部实际 Markdown 文件完整入库，原始文件与数据库记录逐一对应。
- 重复导入不产生重复记录，正文一致性验证通过。
- `SummaryRepository` 正式读 SQLite，研报 API 响应兼容。
- 新增测试与全量后端 pytest 通过。

## Out of Scope

- 新闻、指标、日历、Twitter、公众号、期货、市场行情等其他数据源。
- 前端页面改动。
- 研报文本特征/主题模型分析。
