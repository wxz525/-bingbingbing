# Spec: market-database

## Requirements

### MD-001 资产元数据入库
39 个 `status=ok` 资产 + 1 条 `status=缺失` 的元数据全部写入 `asset_meta` 与 `wind_code_mapping`，完整保留代码对照表的 10 个字段（大类/名称/Wind代码/字段/交易日历/起始/结束/条数/状态/备注）。

### MD-002 时序数据入库
39 个资产 CSV 的每条记录写入 `market_series`，无重复、无遗漏，原始日期与数值不变。

### MD-003 字段区分
`close` 与 `yield` 通过 `field_type` 明确区分；收益率保持原始百分数，不换算、不当作价格。

### MD-004 导入幂等
重复执行导入不产生重复记录，`market_series` 主键唯一，`import_log` 记录文件哈希与统计。

### MD-005 API 兼容
`/api/v1/market/assets`、`/series/{name}`、`/compare`、`/ranking`、`/indicators`、`/indicators/{key}` 响应结构与 CSV 数据源保持一致。

## Acceptance Criteria

- AC-01 39 个资产文件全部入库，无遗漏。
- AC-02 代码对照表 40 行完整入库。
- AC-03 重复导入后记录数不变。
- AC-04 CSV 与 SQLite 查询结果一致。
- AC-05 全量后端 pytest 通过。
