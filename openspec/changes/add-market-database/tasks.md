# Tasks: add-market-database

## 1. 配置与数据库

- [ ] 1.1 `config.py` 新增 `market_db_path`（`data/.market-index/market.db`）。
- [ ] 1.2 `market_repository.py` 新增 `init_schema()`，公开方法改为读 SQLite。

## 2. 导入脚本

- [ ] 2.1 新增 `scripts/import_market.py`，自动识别 39 个资产 CSV + 代码对照，幂等导入。

## 3. 应用装配

- [ ] 3.1 `main.py` 改为 `MarketDataRepository(settings.market_db_path)`。

## 4. 测试

- [ ] 4.1 新增 `tests/test_market_import.py`（导入、类型识别、幂等、回滚）。
- [ ] 4.2 新增 `tests/test_market_repository_db.py`（查询、筛选、一致性、异常）。

## 5. 验收

- [ ] 5.1 真实数据导入 + 完整性检查 + API 兼容验证 + 全量 pytest。
