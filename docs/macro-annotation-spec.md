# 宏观事件标注规范（macro-annotation-v3）

本规范是宏观经济日历事件人工标注的唯一标准。人工确认（`confirmed`）标签是唯一
的标准答案；规则与大模型输出只能作为“建议”，不得直接写入或覆盖已确认标签。

字段、枚举、评分量表、状态机与模型目标的**唯一真源**是
`backend/app/annotation/spec.py`，前端通过 `GET /api/v1/macro-annotation/spec` 获取，
禁止在前后端各自硬编码枚举。

## 1. 适用范围

适用于**经济日历事件**（`event_calendar` 表：CPI、PMI、GDP、就业、央行利率决议、
财政与监管政策、地缘事件等），以及**宏观新闻与资金流研报原文**（`source_type = news / summary`）。
核心字段口径统一，区别只在原文来源。

**不判断“高于/低于市场预期”**：市场预期不可知，标注只记录可观察事实，并给出
“对相关公司或相关行业是利好还是利空”的研判。新闻入库时的自动情绪标签
（`news_tagger.py`）只用于检索与排序，不进入人工标注标准答案。

## 2. 字段定义

| 字段 | 类型 | 枚举 / 范围 | 说明 |
| --- | --- | --- | --- |
| `event_type` | 单选 | `economic_data` / `central_bank` / `fiscal` / `regulatory` / `geopolitical` / `other` | 事件类型 |
| `sentiment` | 单选 | `positive` / `negative` / `neutral` / `uncertain` | 对事件相关公司/行业的利好利空：利好/利空/中性/不确定 |
| `macro_meaning` | 多选 | `growth_up` / `growth_down` / `inflation_up` / `inflation_down` / `easing` / `tightening` / `liquidity_up` / `liquidity_down` / `credit_stress` / `policy_uncertainty` / `risk_appetite_up` / `risk_appetite_down` / `risk_up` / `unclear` | 宏观含义，可多选 |
| `asset_directions` | 对象 | key = `equity` / `bond` / `fx` / `commodity`，value = `{direction, score}` | 各资产独立方向与评分 |
| `direction` | 单选 | `positive` / `negative` / `neutral` / `mixed` / `uncertain` | 多空并存用 `mixed`，无法判断用 `uncertain` |
| `score` | 整数 | `-2 ~ +2`，可空 | 方向强度；无可靠依据留空 |
| `horizon` | 单选 | `short` / `medium` / `long` | 判断成立的时间窗口 |
| `importance` | 单选 | `low` / `medium` / `high` | 事件对市场的影响级别 |
| `confidence` | 单选 | `low` / `medium` / `high` | 标注者对自身判断的置信度 |
| `rationale` | 文本 | 必填（提交/确认时） | 人工判断依据，禁止只写“模型认为” |

### 2.1 评分量表（-2 ~ +2）

| 分值 | 含义 |
| --- | --- |
| `+2` | 显著正面（强确定性利好该资产） |
| `+1` | 偏正面（倾向利好） |
| `0` | 中性或影响微弱 |
| `-1` | 偏负面（倾向利空） |
| `-2` | 显著负面（强确定性利空该资产） |
| 空 | 无可靠依据，不强行打分 |

服务端强制约束：`direction` 为 `mixed` / `uncertain` 时**不允许**填写评分；
填写评分前必须先给出方向。

### 2.2 影响期限 `horizon`

| 值 | 口径 |
| --- | --- |
| `short` | 公布后 1 个交易日至 2 周内，主导资产价格的即时反应 |
| `medium` | 1 至 3 个月内的宏观叙事与仓位调整 |
| `long` | 3 个月以上，改变中期趋势或政策路径 |

一个事件只选**影响最确定**的主窗口；若短中长期均有影响，在 `rationale` 补充说明。

### 2.3 事件重要性 `importance`

| 值 | 口径 |
| --- | --- |
| `low` | 常规数据，影响局限于单一资产或幅度低于历史中位数 |
| `medium` | 主流关注数据（核心 CPI、PMI、常规利率决议），影响多个资产 |
| `high` | 系统重要性事件（大型经济体利率决议、超预期通胀/就业、突发地缘冲突），可能改变宏观主线或触发跨资产共振 |

判断顺序：是否改变宏观主线 → 是否跨资产共振。禁止用不透明综合分替代该字段。

### 2.4 置信度判断标准

- `high`：事实、利好利空指向与传导逻辑清晰，且历史表现一致。
- `medium`：事实与传导逻辑明确，但幅度或方向存在分歧。
- `low`：信息不足、多空并存或传导逻辑不清，仅作弱判断。

## 3. 特别处理规则

1. **CPI 走高 ≠ 所有资产利空**：先给宏观含义（如 `inflation_up` + `tightening`），
   再分别推导各资产方向（权益/债券偏负面、商品偏正面、汇率不确定），
   并单独判断对相关公司/行业是利好还是利空。
2. **关键词不能决定标签**：“降息”“增长”“利好”只是线索，必须结合宏观含义与各资产方向。
3. **反向指标**：失业率、初请/续请失业金等指标数值上升代表增长承压，规则建议会按极性
   换算（`numeric.indicator_polarity`），人工仍需复核。
4. **否定 / 转折 / 引用观点 / 多空并存**：允许标为 `mixed` 或 `uncertain` 并说明原因。
5. **缺失预测值 / 区间值 / 不可比较**：不影响标注；`sentiment` 可标 `uncertain`，
   资产方向可标 `uncertain`，不强行打分。
6. **前值修订**：原始文本含“修正/修订”时规则建议会标记 `revision` 并降低置信度，
   人工需确认可比性。
7. **同名不同国家/地区指标**：以 `event_id`（含公布日期 + 国家 + 指标名）为准，
   不使用指标名做全局匹配。

## 4. 时间字段

| 字段 | 含义 | 来源 |
| --- | --- | --- |
| `period` | 数据所属时期（如 `12月`、`2026年1月`） | 从指标名解析，无法解析留空 |
| `release_at` | 数据实际公布时间 | `event_calendar.occur_datetime`，统一为 `YYYY-MM-DDTHH:MM:SS` |
| `event_at` | 事件发生时间 | 源数据无则为空，不伪造 |
| `ingested_at` | 数据进入本系统时间 | 首次标注入库时间（系统生成） |
| `annotated_at` / `reviewed_at` | 标注 / 复核时间 | 系统生成（UTC） |

- 时间统一存 UTC ISO 格式；非法日期（如 `2024-02-30`）直接拒绝写入。
- 训练与回测只按 `release_at` 排序与切分，不使用 `ingested_at` 或 `annotated_at`。
- `release_at` 缺失或非法的样本在训练中**排除**，并在训练报告 `excluded_samples`
  与 `warnings` 中列明数量与原因，不按空字符串排序混入。

## 5. 状态机与人工流程

```
（无记录）──claim──> draft ──submit──> submitted ──confirm──> confirmed
                       ▲                   │  │                  │
                       │                   │  └──arbitrate──────> confirmed（仲裁改判，产生新版本）
                       ├──────revise───────┘                     │
                       │                                          │
                       └──────────────── revise ──────────────────┘
                    submitted ──reject──> rejected ──revise/submit──> draft / submitted
```

- `draft`：待标注 / 草稿
- `submitted`：已标注，待复核
- `confirmed`：已确认，**唯一**可进入训练集的状态
- `rejected`：已驳回

约束：

1. 状态流转必须命中 `spec.ALLOWED_TRANSITIONS`，否则返回 400。
2. 已确认标签不得被规则/模型建议覆盖；修改必须 `revise` 回到草稿再走复核，
   且每次写入都会追加历史快照（版本、操作人、动作、备注、时间）。
3. 提交/确认必须填写 `rationale`；退回/驳回必须填写复核意见。
4. 并发写入使用 `version` 乐观锁，版本不匹配返回 409，不静默覆盖他人修改。

### 5.1 人工检测（标注）操作流程

1. **领取任务**：`POST /events/{id}/claim`。已被他人领取时返回 409；
   确需接管由管理员显式 `allow_takeover=true`，并在历史中留痕。
2. **双人独立标注**：第二标注者用 `POST /events/{id}/peer` 提交独立标签，
   不改变主标注状态；两名标注者必须不同人。
3. **分歧识别**：`GET /events/{id}` 返回 `agreement`，列出 `event_type`、`sentiment`、
   `horizon`、`importance`、四类资产方向与 `macro_meaning` 的一致情况和 `disagreements`。
4. **仲裁**：复核者用 `action=arbitrate` 提交最终标签，系统自动把双方标签与分歧字段
   写入审计备注（`macro_annotation_history.note`），并生成 `confirmed` 新版本。
5. **质检抽检**：`GET /quality/sample` 按低置信度、双人分歧、规则/人工冲突、
   稀有标签、高重要性优先抽取已确认样本，返回 `sample_reasons`。
6. **一致性统计**：`GET /agreement` 输出每个字段的 `sample_count`、原始一致率与
   Cohen's kappa；样本少于 30 对时指标波动大，需结合具体样本复查。
7. **导出**：`GET /export?fmt=csv|json` 导出标注数据（含方向/评分/期限/重要性/时间口径），
   用于人工复核与后续训练。

## 6. 权限（最小可行隔离）

| 角色 | 权限 |
| --- | --- |
| `viewer` | 无标注相关权限（读取受限接口也会 403） |
| `analyst` | 列表/详情/统计、领取、保存草稿、提交复核、第二标注、生成建议、查看模型 |
| `admin` | analyst 全部权限 + 复核（确认/退回/驳回/仲裁）、一致性、抽检、导出、训练、启用/回滚模型 |

认证开启（`AUTH_ENABLED=true`）时按 JWT 角色校验；关闭时本地开发按匿名 admin 放行，
生产必须开启并配置 `AUTH_USERS`。

以上角色校验的前提是内部工具已开启（`INTERNAL_ANNOTATION_ENABLED=true`）；未开启时
所有内部标注接口在角色校验之前直接返回 404 `INTERNAL_FEATURE_DISABLED`，详见第 9 节。

## 7. 模型迭代

### 7.1 训练目标（互相独立，各自出指标）

| 目标 | 类型 | 基线对照 |
| --- | --- | --- |
| `event_type` 事件类型 | 单标签 | 关键词规则 |
| `sentiment` 利好利空 | 单标签 | 多数类 |
| `macro_meaning` 宏观含义 | 多标签（one-vs-rest） | 最高频标签集合 |
| `direction:equity` / `bond` / `fx` / `commodity` | 4 个单标签 | 关键词规则 / 多数类 |
| `intensity` 影响强度（-2~+2） | 单标签 | 多数类 |
| `horizon` 影响期限 | 单标签 | 多数类 |
| `importance` 事件重要性 | 单标签 | 多数类 |

- 采用“按目标分别训练”的多任务方案：当前样本量小、标签缺失不齐，
  共享编码器的多任务结构容易让缺失标签的目标污染其他目标；
  分别训练可对每个目标独立给出样本量、分布、指标与“样本不足”结论。
- 特征：字符 2-gram TF-IDF（纯 Python，无第三方依赖），只用标签之前可观测的
  字段（指标名、实际/预期/前值原文、国家代码），不把标签泄漏进特征。

### 7.2 数据与切分

1. 只使用 `status = confirmed` 的样本；草稿、待复核、驳回、模型预测都不进入训练。
2. 按 `release_at` 升序，以**事件组**为单位切分，最后一段作为测试集。
3. 事件组 = `event_group`（标注时记录）或 `公布日 | 国家 | 归一化指标名`；
   同一公布日的近重复文本强制同组，避免多来源报道跨集合泄漏。
4. 若全部样本属于同一事件组，退化为按单条时间切分并在 `warnings` 中说明。
5. 缺失/非法 `release_at` 的样本单独排除并计入 `excluded_count`。

### 7.3 指标与置信度

- 单标签：accuracy、macro P/R/F1、分标签 P/R/F1、混淆矩阵、support、样本数。
- 多标签：micro P/R/F1、macro P/R/F1、exact match、分标签指标。
- 每个目标同时给出基线指标与 `delta_vs_baseline`；不只看 Accuracy。
- 样本 < 30 或单类 < 5 时输出明确 warning，不宣称模型可靠；
  目标样本 < 10 或类别 < 2 时目标状态标为 `insufficient_samples` / `insufficient_classes`。
- 置信度来源固定为 `similarity_margin`（最近质心余弦相似度第一名与第二名差距），
  **不是概率**，不做概率化包装。

### 7.4 版本、启用与回滚

1. 训练默认 `is_active = false`，只是候选版本。
2. 管理员 `POST /models/{version}/activate` 显式启用后才能作为当前建议模型。
3. 可回滚到任意历史版本（重新 activate 旧版本）。
4. `GET /models/compare` 比较两个版本各目标主指标。
5. `GET /models/{version}/errors` 查看测试集错分样本，用于错误复盘与主动学习。
6. **禁止**自动在线学习、禁止自动覆盖已确认标签。

## 8. 接口一览（前缀 `/api/v1/macro-annotation`）

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/spec` | analyst+ | 标签规范、枚举中文标签、评分量表、期限/重要性口径、模型目标 |
| GET | `/events` | analyst+ | 事件列表（日期/类型/状态/重要性/领取人/关键词/是否有标签 + 分页） |
| GET | `/events/{id}` | analyst+ | 事件详情 + 人工标签 + 双人标签 + 一致性 + 建议 + 历史 |
| POST | `/events/{id}/claim` | analyst+ | 领取任务（冲突 409） |
| POST | `/events/{id}/release` | analyst+ | 释放领取 |
| PUT | `/events/{id}/annotation` | analyst+ | 保存草稿 / 提交复核（乐观锁） |
| POST | `/events/{id}/peer` | analyst+ | 第二标注者独立标注 |
| POST | `/events/{id}/review` | admin | 确认 / 退回 / 驳回 / 仲裁 |
| POST | `/events/{id}/suggest` | analyst+ | 规则建议（含命中规则与输入证据） |
| POST | `/events/{id}/predict` | analyst+ | 训练模型建议（含各目标置信度与证据） |
| GET | `/assignments` | analyst+ | 任务领取情况 |
| GET | `/stats` | analyst+ | 待标注/待复核/已确认/驳回/分歧数与各标签分布 |
| GET | `/labels/distribution` | analyst+ | 标签分布（默认仅已确认） |
| GET | `/agreement` | admin | 标注者一致性（原始一致率 + Cohen's kappa + 样本量） |
| GET | `/quality/sample` | admin | 质检抽样（低置信度/分歧/冲突/稀有/高重要性优先） |
| GET | `/export` | admin | 导出 CSV / JSON |
| POST | `/models/train` | admin | 训练（仅已确认样本，产出候选版本） |
| GET | `/models/runs` | analyst+ | 训练历史 |
| GET | `/models/active` | analyst+ | 当前生效模型 |
| GET | `/models/compare` | analyst+ | 两版本对比 |
| GET | `/models/{version}` | analyst+ | 单次训练报告（含各目标） |
| GET | `/models/{version}/errors` | analyst+ | 错误样本复盘 |
| POST | `/models/{version}/activate` | admin | 启用 / 回滚 |

分页上限 500，单次导出上限 20000 行；所有枚举、日期、评分区间、状态流转与权限
均在后端校验并返回明确错误码。

## 9. 内部工具开关与客户隔离（必读）

宏观事件人工标注属于**内部研发/投研工具，不是客户功能**。客户交付版本不得显示或
开放标注页面、复核入口、仲裁与训练等管理操作。隔离分三层，缺一不可：

| 层 | 机制 | 客户版默认行为 |
| --- | --- | --- |
| 路由注册 | `create_app()` 仅在 `INTERNAL_ANNOTATION_ENABLED=true` 时 `include_router(annotation_router)` | 路由不注册，`/openapi.json` 中无 `macro-annotation` 路径与 tag |
| 请求校验 | router 级依赖 `require_internal_annotation`，关闭时在角色校验前返回 404 `INTERNAL_FEATURE_DISABLED` | 任意方法、任意路径、带不带 token 均 404（不泄露功能存在性） |
| 前端入口 | `VITE_INTERNAL_ANNOTATION_ENABLED` 控制导航项与 `?section=annotation` 回落 | 不渲染“事件标注（内部）”，URL 直接访问回落到“市场总览” |

前端开关只负责隐藏入口，**判定与权限一律以后端为准**；即使前端被改，关闭状态下
接口仍 404，开启后未授权角色仍 401/403。

### 9.1 配置项与默认值

| 变量 | 默认值 | 作用 |
| --- | --- | --- |
| `INTERNAL_ANNOTATION_ENABLED` | `false` | 后端总开关：是否注册内部标注路由（见 `backend/app/config.py`） |
| `VITE_INTERNAL_ANNOTATION_ENABLED` | `false` | 前端构建开关：是否渲染内部标注导航与页面 |
| `ANNOTATION_DB_PATH` | 空 → `<data>/.annotation-index/annotation.db` | 标注库位置（标注、审核历史、模型产物） |
| `AUTH_ENABLED` | `false` | 权限总开关；生产必须为 `true` |
| `AUTH_USERS` | 空 | `用户名:密码:角色` 列表；内部启用需至少配置 `analyst` 与 `admin` 账号 |

样例见根 `.env.example`、`backend/.env.example`、`frontend/.env.example`，默认值均为关闭。

### 9.2 内部环境启用步骤

1. 后端：在内部环境 `.env` 设 `INTERNAL_ANNOTATION_ENABLED=true`，并开启认证
   `AUTH_ENABLED=true`、配置 `AUTH_USERS=alice:pwd:analyst,bob:pwd:admin`、`JWT_SECRET=<随机值>`。
2. 前端：构建时设 `VITE_INTERNAL_ANNOTATION_ENABLED=true`
   （本地 `frontend/.env`，或 Docker 构建参数 `--build-arg VITE_INTERNAL_ANNOTATION_ENABLED=true`）。
3. Docker：`INTERNAL_ANNOTATION_ENABLED=true docker compose up -d --build`，
   compose 会把该变量透传给 backend，并作为前端构建参数。
4. 用 `analyst` 账号登录 → 导航“事件标注（内部）” → 筛选事件 → 打开详情 → 选标签、
   写依据 → 保存草稿 / 提交复核。
   前端没有独立登录页，标注接口从浏览器 `localStorage` 的 `token` 读取 JWT：

   ```powershell
   $body = '{"username":"alice","password":"<你的密码>"}'
   (Invoke-RestMethod -Uri http://127.0.0.1:8000/api/v1/auth/token -Method Post `
     -ContentType application/json -Body $body).access_token
   ```

   在浏览器控制台执行 `localStorage.setItem('token', '<access_token>')` 后刷新页面即可。
5. 用 `admin` 账号复核：确认 / 退回 / 驳回 / 仲裁；`POST /models/train` 训练，训练产出
   候选版本，需显式 `activate` 才生效。

### 9.3 客户/生产隔离

- 不设置上述两个开关（或显式设为 `false`）即为客户版：导航无入口，接口 404。
- 客户部署说明与客户功能清单**不得**把内部标注、复核、仲裁、训练列为交付功能。
- 关闭 UI/接口**不会**删除 `annotation.db` 中的标注记录、审核历史与模型产物；
  `AnnotationRepository.init_schema()` 无条件执行，仅做幂等建表/迁移。

### 9.4 标注结果进入训练集的资格

仅 `status = confirmed` 的标签可作为训练真值；草稿、待复核、驳回、模型预测均被排除。
训练接口在服务端再次校验状态（不依赖前端），并把被排除样本数与原因写入训练报告
（含缺失/非法 `release_at` 的样本）。训练产出 `is_active = false` 的候选版本，
不覆盖人工标签、不自动启用。
