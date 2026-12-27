# 时间戳统一处理说明（新闻 / 日历 / 研报 / 行情 / 指标）

本文件对应“金融历史数据时间戳统一处理”任务，说明**时间从哪里来、怎么转换、历史分析怎样避免使用未来信息**。
代码入口：`backend/app/time_utils.py`（换算）、`backend/app/time_policy.py`（各数据源口径）。

## 1. 统一字段

| 字段 | 含义 | 来源 |
| --- | --- | --- |
| `published_at` | 信息对外发布时间 | 原始数据（新闻第 8 列 Unix 时间戳）；只有日期时为 NULL |
| `event_time` | 事件实际发生时间 | 原始数据明确给出时才填；新闻 CSV 没有该字段，因此新闻**不自造事件时间** |
| `available_at` | 历史分析中最早允许使用的时刻 | 由 `published_at` / 日期按规则推定，带 `availability_basis` |
| `ingested_at` | 本次写入本系统数据库的时间 | 导入时生成，**不得**当作历史可用时间 |
| `source_timezone` | 原始时间所属时区 | 数据源配置；未知时为 NULL，不猜北京时间 |
| `time_precision` | 原始精度 `millisecond/second/minute/date/unknown` | 解析时识别 |
| `raw_*` | 原始时间值（时间戳/日期字符串） | 原样保留，便于追溯 |
| `trade_date` | 交易日归属（新闻沿用原表的“发布日期”语义） | 由发布时间折算到北京时间日期 |

存储统一为**固定毫秒**的 UTC 文本 `2024-05-10T07:00:00.000Z`（可按字典序比较/排序，等宽保证文本比较与时间比较等价）；不足毫秒一律**向下截断**，不向上取整。固定存储格式**不代表**原始数据有毫秒精度，原始精度另存 `time_precision`。页面展示再转北京时间，转换不依赖运行机器的本地时区。

## 2. 各数据源口径

| 数据源 | 原始时间字段 | 时区依据 | 精度 | `available_at` 规则 | 未知情况 |
| --- | --- | --- | --- | --- | --- |
| 新闻（财联社 CSV） | 第 8 列发布 Unix 秒、第 9 列采集 Unix 秒、第 10 列日期 | Unix 时间戳是绝对时刻，按 UTC 解释后折算北京 | second / date | 口径 A（默认 `NEWS_AVAILABILITY_MODE=public`）：发布时间 + `NEWS_AVAILABILITY_DELAY_SECONDS`；口径 B（`observed`）：不早于历史采集时间 | 无可靠时间 → `available_at=NULL`，严格模式排除 |
| 宏观经济日历 | `OccurDate` + `OccurTime` | 数据提供方未说明时区 → 默认**未确认**；配置 `CALENDAR_SOURCE_TIMEZONE` 后才解析计划时刻 | minute | 严格口径 `available_at` 恒为空（实际公布时间未知）；计划时刻单独放在 `planned_at`；`CALENDAR_ALLOW_ESTIMATED_AVAILABLE=true` 时另给 `estimated_available_at`（仅展示，`quality=estimated`） | 时区未确认 → `planned_at`/`available_at` 均为空、`time_quality=unknown` |
| 资金流研报 | 文件名/正文日期 | 北京时间 | date | 次日 00:00（`date_conservative`） | 无日期 → NULL，严格模式排除 |
| Twitter | `created_at_twitter` 等原生字段 | 推文时间自带偏移，按偏移转 UTC | second | 按原生创建时间（若启用采集兜底则取较晚者） | 缺失 → NULL |
| 公众号 | 发布日期 | 北京时间 | date | 次日 00:00（`date_conservative`） | 缺失 → NULL |
| 行情 | `trade_date`（交易日） | 按 `asset_meta.trading_calendar` 映射交易所时区 | date | 收盘后可读：A 股 15:00、HKEX 16:00、NYSE/NASDAQ 16:00、TSE 15:00、LSE 16:30；欧交所/商品期货按常规时段近似；夜盘品种次日 03:00；债券与 7×24 序列按次日零点保守 | 未配置日历 → `available_at=NULL`、`quality=unknown` |
| X01–X31 衍生指标 | 观测日期 | 北京时间 | date | 观测日后次日零点（`date_conservative`），严格模式下视为“无发布时刻” | 无发布规则 → 降级为保守/排除 |
| 商品期货成交额 | 统计日期 | 北京时间 | date | 次日零点（当日成交额盘中不可知） | 缺失 → NULL |

## 3. 新闻：发布时间 ≠ 事件时间 ≠ 交易日

- 发布时间只取原始第 8 列，不把正文里的“今日/上午”等模糊表述编造成事件时间；`event_time` 一律为空。
- 采集时间（第 9 列）单独存 `source_collected_at`；采集早于发布只记异常，不交换字段。
- 原始日期（第 10 列）保留在 `raw_date`；与发布时间折算日期不一致时计入 `date_mismatch` 质量统计，`trade_date` 以发布时间为准。
- 交易日对齐与“能不能用”分开：新闻 16:37 发布 → 不能用于当日 15:00 收盘决策；是否可用于下一交易日仍由 `available_at <= as_of` 决定。

## 4. 历史分析防未来信息

- 所有历史入口都接受 `as_of`（北京时间；只给日期表示当天 00:00；也可传带 Z 的 UTC 时刻）。
- **`as_of` 严格校验**：未传 → 普通浏览维持原行为；传了但无法解析（乱字符串、`2024-02-30`、空字符串、非法偏移）→ 返回 **422 `INVALID_AS_OF`**，绝不退化成“不过滤”。
- 过滤条件：`available_at IS NOT NULL AND available_at <= as_of`；`available_at` 为空一律排除，**不会退回成仅按日期过滤**。
- 比较双方都先归一成固定毫秒 UTC 文本（`as_of` 也走同一格式），同一秒内 `07:00:00.500Z` 在 `07:00:00.000Z` 之下不可用。
- 聚合前先过滤：`/sentiment/series`、`/sentiment/overview` 在 SQL 的 `WHERE` 中先按 `available_at` 过滤，再 `GROUP BY`。
- 行情：`/market/series/{name}?as_of=...` 逐点判断“该交易日收盘是否已到”，并返回 `excluded_points`。
- 研报：`/summaries?as_of=...` 只返回次日零点前已可用的研报。
- 普通浏览接口不传 `as_of` 时行为与原来一致（展示全量），页面会标注“发布时间/可用时间”。

## 4.1 夏令时

- 不存在的本地时间（春季拨快缺口）→ 解析失败。
- 存在歧义的本地时间（秋季重复出现的小时）→ 解析失败，**不替数据源选 fold**；必须由数据源提供明确 UTC 偏移（或直接给 UTC）才能入库。
- 有明确偏移的字符串（`2024-11-03T01:30:00-04:00`）按偏移正确换算。

## 4.2 宏观日历：计划时间 ≠ 实际公布

- `planned_at`（原始 OccurDate/OccurTime 解释结果）、`actual_published_at`（原始数据没有，恒空）、`available_at`（严格口径，恒空）三者分开。
- 计划时间到达不代表实际值已公开：实际值不进入严格历史分析，除非将来接入可信的实际公布时间。
- 前值/预测值/实际值的可用时间不同：`forecast_available_at` 单独给出（预测可能在事件前公开，仍标推定）；`available_at` 仅代表实际值。
- 原始数据没有历史修订版本，修订偏差无法还原（见第 7 节）。

## 5. 迁移与重建

- 索引结构版本：`NEWS_SCHEMA_VERSION = 2`（`backend/app/news_repository.py`）。
- 启动时若 `meta.schema_version` 不匹配：若原始 CSV 存在 → 后台流式重建到临时库，校验通过后原子替换 `news.db`（失败保留旧库）；若 CSV 不存在 → `migrate_existing()` 原地迁移。
- `migrate_existing()` 的行为（保守优先）：
  1. 只做 `ADD COLUMN`，不删列、不改旧字段含义；迁移前尝试复制 `news.db.bak-v1`（空间不足时跳过复制，仍然只加列）。
  2. 早期秒级文本统一规范成固定毫秒格式，保证与 `as_of` 的比较等价。
  3. 旧记录**没有可信发布时间**：`available_at` 保持 NULL，`time_precision=date`，`availability_basis=legacy_trade_date_unknown`。`trade_date` 只能证明日期，不能证明当时已公开，因此不自动当作严格可用时间，等 CSV 重建时按真实发布时间补齐。
  4. 逐条流式读取（`execute` 游标 + 2000 条一批），不会把 90 万行 `fetchall()` 进内存。
  5. 可重复执行：重复迁移不新增列、不产生重复记录。
- 手动重建（在 `backend` 目录）：

```powershell
python -c "from pathlib import Path; from app.news_repository import NewsIndexRepository; r=NewsIndexRepository(Path('..')/'data'/'新闻'/'无标题.csv', Path.home()/'.cache'/'fund-archive'/'news.db'); r.build(); print(r.meta())"
```

## 6. 运行与验证

```powershell
cd backend
python -m pytest -q tests/test_time_utils.py tests/test_news_time.py   # 时间工具 + 新闻时间/as_of/迁移
python -m pytest -q tests/test_calendar_service.py tests/test_app_integration.py
```

手工验证历史截止时间：

```text
GET /api/v1/news?as_of=2024-05-10 15:00:00            # 只有 15:00 前可用的新闻
GET /api/v1/news?as_of=invalid                        # 422 INVALID_AS_OF（不会返回全量）
GET /api/v1/sentiment/series?topic=货币政策&as_of=2024-05-10
GET /api/v1/market/series/沪深300?as_of=2024-05-10 15:00:00
GET /api/v1/news/meta                                 # 时间质量统计（precision_counts / time_quality）
```

## 7. 仍然存在的限制（不要当成已解决）

1. 日历 `OccurTime` 的时区未由数据方确认；未配置 `CALENDAR_SOURCE_TIMEZONE` 前 `planned_at` 为空，配置后也只得到计划时刻，实际值仍不进入严格历史分析。
2. 新闻索引迁移后若未用原始 CSV 重建，旧记录的 `available_at` 为空（`legacy_trade_date_unknown`），严格历史查询会排除这些旧记录。
3. 宏观指标只有当前一版数据：`IndicatorFormer/Fact` 的历史修订版本无法还原，不能宣称已消除修订偏差。
4. `IndicatorForecast` 的首次发布时间未知，按保守规则处理并标注推定。
5. 研报、公众号只有日期，`published_at` 保持为空（`time_precision=date`），可用时间只是保守推定。
6. 欧交所、COMEX/NYMEX/IPE 的结算时刻按常规时段近似，标记 `quality=estimated`。
7. 债券收益率（`中债公布日`、`该序列实际公布日`）与 7×24 序列（汇率/加密）的供应商切分口径未确认，按次日零点保守处理。
8. 交易日历目前只有“是否交易日”信息，节假日顺延依赖原始序列本身的日期覆盖；缺失时不做加一天推算。
9. 无时区且落在夏令时重复区间的数据会被判为解析失败（不会猜测 fold），需要数据源补偏移或改用 UTC。
