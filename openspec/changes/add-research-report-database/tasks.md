# Tasks: add-research-report-database

## 1. 配置与数据库

- [ ] 1.1 `config.py` 新增 `reports_db_path`（`data/.reports-index/reports.db`）。
- [ ] 1.2 `SummaryRepository` 新增 `init_schema()`，公开方法改为读 SQLite。

## 2. 导入脚本

- [ ] 2.1 新增 `scripts/import_reports.py`，递归扫描、完整入库、幂等。

## 3. 应用装配

- [ ] 3.1 `main.py` 改为 `SummaryRepository(settings.reports_db_path)`。

## 4. 测试

- [ ] 4.1 新增导入测试（编码、同名、同日多篇、幂等、回滚等）。
- [ ] 4.2 新增 Repository 测试（列表/详情/筛选/分页/一致性/异常）。

## 5. 验收

- [ ] 5.1 真实导入 + 全量正文一致性 + 完整性 + API 兼容 + 全量 pytest。
