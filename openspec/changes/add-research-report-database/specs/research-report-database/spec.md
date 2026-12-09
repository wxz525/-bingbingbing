# Spec: research-report-database

## Requirements

### RR-001 全文完整入库
全部 Markdown 研报的完整正文写入 `research_reports.content`，保留标题、段落、列表、引用、表格、代码块与换行，不做改写/压缩。

### RR-002 元数据保留
保留原始文件名 `name`、相对路径 `relative_path`、日期 `report_date`、机构 `institution` 及可获得的标签（topics/market_level/sentiment）；无法提取时置 NULL，不编造。

### RR-003 唯一约束
`relative_path` 唯一；同一天多篇研报独立存储；不以标题/日期为主键。

### RR-004 导入幂等
重复导入不产生重复记录；内容变化的文件按 `relative_path` 冲突更新。

### RR-005 API 兼容
`/api/v1/news/summaries`、`/summaries/{name}` 响应结构、排序、筛选、分页与改造前一致；`SummaryRepository` 正式读 SQLite。

## Acceptance Criteria

- AC-01 全部实际文件入库，无遗漏。
- AC-02 原始文件与数据库记录逐一对应（哈希一致）。
- AC-03 重复导入后记录数不变。
- AC-04 全量正文一致性验证通过。
- AC-05 全量后端 pytest 通过。
