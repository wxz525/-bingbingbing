# bingbingbing 金科TRAE竞赛项目

小组3人协作项目

## 目录说明
- openspec：需求规格四件套（proposal / design / spec / tasks）
- backend：FastAPI 后端服务（行情 / 资讯 / 指标 / 日历 / 期货 / 公众号 / Twitter 接口）
- frontend：Vue3 + Vite 前端页面
- data‑etl：竞赛数据集 ETL 入库脚本、建表 SQL 与数据字典（data‑etl/docs）
- docker：容器内受保护的建表初始化脚本
- docker-compose.yml：前端 / 后端 / 中间件一键启动编排

## 组件确认（以代码为准）

| 组件 | 是否使用 | 证据 |
| --- | --- | --- |
| MySQL | ✅ 使用 | `data‑etl/scripts/common/db.py` `get_mysql_conn()`、`backend/app/database.py`、`data‑etl/sql/01_mysql_ddl.sql`（gy_meta 元数据层） |
| ClickHouse | ✅ 使用 | `data‑etl/scripts/common/db.py` `get_ch_client()`、`data‑etl/sql/02_clickhouse_ddl.sql`（gy_dw ODS/DWD/DWS） |
| MinIO | ✅ 使用 | `data‑etl/scripts/common/db.py` `get_minio_client()`、`data‑etl/scripts/etl_report_minio.py`（研报正文） |
| Redis | ❌ 未使用 | 后端与 ETL 代码中无任何引用，未编排 |
| Kafka | ❌ 未使用 | 后端与 ETL 代码中无任何引用，未编排 |

另外两点运行时事实，编排时已据此设计：

1. **FastAPI 运行时不查询 MySQL**：行情/资讯/指标等数据来自本地 `data/` 目录（CSV/XLSX）与 SQLite 索引缓存，`backend/app/database.py` 目前未被任何接口调用。后端仍要求 `MYSQL_USER` / `MYSQL_PASSWORD`（配置校验必填），因此 compose 会注入这两个变量，但未让 backend 依赖 MySQL 健康状态。
2. **`data/` 只读挂载**：容器内 `DATA_DIR=/app/data` 只读，七个 SQLite 索引（市场行情、研报、指标、日历、公众号、Twitter、期货）统一改写到命名卷 `backend_cache`（`/app/cache`），不污染原始数据目录。
3. **MinIO 镜像来源**：MinIO 官方社区镜像已从 Docker Hub / quay.io 下架（实测 `minio/minio:latest` 返回 404）。编排默认改用仍可拉取的 `bitnamilegacy/minio:2025.7.23-debian-12-r5`，数据目录为 `/bitnami/minio/data`；如改用自己的镜像，通过 `MINIO_IMAGE` 覆盖并同步调整卷挂载点。

## 环境要求

- Docker Engine 24+ / Docker Desktop（含 Compose v2，`docker compose version` 可用）
- 建议内存 ≥ 4 GB、磁盘预留 ≥ 10 GB（镜像 + 数据卷）
- 原始数据目录（约 1.9 GB，**不随仓库提交**）：默认读取仓库上一级的 `../data`，内含 `目标资产价格变量/`、`新闻/`、`全球资金信息摘要/`、`指标集1_数据.xlsx` 等
- 端口占用：8080（前端）、8000（后端）、3306（MySQL）、8123/9000（ClickHouse）、9002/9003（MinIO）

> 后端与 ETL 依赖的 Python / Node 只在镜像内安装，宿主机无需准备。若要本地开发（不走容器），见文末「本地开发」。

## 一键启动

```bash
cd -bingbingbing
cp .env.example .env      # 必须：至少修改 MYSQL_PASSWORD / CLICKHOUSE_PASSWORD / MINIO_SECRET_KEY / JWT_SECRET
docker compose up -d --build
docker compose ps
```

Windows PowerShell 用 `Copy-Item .env.example .env` 代替 `cp`；其余命令相同。

首次启动会构建前后端镜像并初始化数据卷；`backend` 健康检查通过后 `frontend` 才会启动。

访问地址：

| 入口 | 地址 | 说明 |
| --- | --- | --- |
| 前端页面 | http://localhost:8080 | nginx 托管构建产物，`/api/` 反向代理到后端 |
| 后端 API | http://localhost:8000/api/v1/market/assets | 直连后端（同源代理之外的调试入口） |
| 后端文档 | http://localhost:8000/docs | FastAPI 自带 |
| MinIO 控制台 | http://localhost:9003 | 账号见 `.env` 的 `MINIO_ACCESS_KEY` / `MINIO_SECRET_KEY`（镜像不含控制台时该端口无 UI，不影响 S3 API） |
| ClickHouse HTTP | http://localhost:8123 | `curl 'http://localhost:8123/?query=SELECT%201'` |

前端请求走同源 `/api/`（构建参数 `VITE_API_BASE_URL=/`），容器部署无需处理跨域。

启动后先执行一次「数据初始化 → 应用索引」，否则市场行情 / 指标 / 日历 / 公众号 / Twitter / 期货 / 研报页面会因索引库为空而返回空或报错。

### 数据目录不在上一级？

编排用 `DATA_HOST_DIR` 指定宿主机数据目录，默认 `../data`：

```bash
# .env
DATA_HOST_DIR=./data      # 数据放在仓库内时
DATA_HOST_DIR=D:/dataset  # 绝对路径亦可
```

目录缺少 `代码对照.csv` 时，行情接口会返回空列表而不是报错；前端表现为页面无数据，请先确认挂载目录内容：

```bash
docker compose exec backend ls /app/data
```

## 数据初始化

### 1. 应用索引（必做一次）

后端的市场行情 / 研报 / 指标 / 日历 / 公众号 / Twitter / 期货接口读取 `backend_cache` 卷内的 SQLite 索引库；未初始化时这些接口返回空或 500。用一次性服务导入（导入脚本均为 `ON CONFLICT` / `INSERT OR IGNORE`，可重复执行）：

```bash
docker compose --profile init run --rm data-init
```

它依次执行 `backend/app/scripts/import_*.py`，把 `data/` 下的 `目标资产价格变量/`、`指标集1_数据.xlsx`、`日历数据.xlsx`、`公众号.xlsx`、`商品期货日成交额.xlsx`、`科技.csv`、`全球资金信息摘要/` 导入 `/app/cache/*.db`。其中新闻索引由后端启动后在后台线程自动构建（首次打开资讯页稍慢），无需此步；研报索引必须由本步骤导入。

> 本地（非容器）启动时无需手工导入：后端启动后会检查各索引库，缺失的会在后台从 `data/` 原始表格自动重建（已存在的跳过），日志前缀为 `[app.index_bootstrap]`。若原始表格也不存在，对应页面为空并打印跳过原因。

### 2. ETL 建库入库（可选）

建表脚本 `data‑etl/sql/01_mysql_ddl.sql`、`02_clickhouse_ddl.sql` **都含 `DROP TABLE IF EXISTS`**，属“重建式”脚本：重复执行会清空同名表。因此编排**不会**在 `up` 时自动执行它们，而是提供带保护的一次性服务：

```bash
# 首次建表：目标表不存在时才执行 DDL
docker compose --profile init run --rm db-init
docker compose --profile init run --rm clickhouse-init

# 执行 ETL（约 1.9 GB 原始数据，耗时较长）
docker compose --profile etl run --rm etl

# 核对入库行数（存在丢数据时退出码为 1）
docker compose --profile etl run --rm etl python test/verify_rowcount.py
```

防误删规则（实现见 `docker/db-init/mysql-init.sh`、`clickhouse-init.sh`）：

- 检测到 `gy_meta.dim_asset` / `gy_dw.ods_market_price` 已存在时，打印提示并**跳过**，退出码 0；
- 确认要重建（会丢数据）时显式开启：

```bash
ALLOW_REINIT=1 docker compose --profile init run --rm db-init
ALLOW_REINIT=1 docker compose --profile init run --rm clickhouse-init
```

Windows PowerShell 不支持 `VAR=1 命令` 前缀写法，改为：

```powershell
$env:ALLOW_REINIT="1"
docker compose --profile init run --rm db-init
docker compose --profile init run --rm clickhouse-init
Remove-Item Env:ALLOW_REINIT
```

> MinIO 的 bucket（`research-reports`）由 ETL 脚本自动创建，无需手动初始化。

## 停止与清理

```bash
docker compose stop                 # 停止容器，保留数据
docker compose down                 # 删除容器与网络，保留命名卷
docker compose down -v              # 连同 mysql_data / clickhouse_data / minio_data / backend_cache 一起删除（数据不可恢复）
docker compose logs -f backend      # 跟踪日志
docker compose up -d --build        # 改代码后重建
```

命名卷：`mysql_data`（MySQL）、`clickhouse_data`（ClickHouse）、`minio_data`（MinIO 对象）、`backend_cache`（SQLite 索引缓存）。原始 `data/` 目录只读挂载，不会被容器修改。

## 常见错误处理

| 现象 | 原因与处理 |
| --- | --- |
| `error while interpolating ... MYSQL_PASSWORD` | 未创建 `.env` 或变量为空。执行 `cp .env.example .env` 并填写密码 |
| `port is already allocated` | 宿主机端口被占用（本机已装 MySQL 时 3306 常见）。改 `.env` 的 `MYSQL_HOST_PORT` / `FRONTEND_HOST_PORT` 等映射端口 |
| 前端页面能开但接口 502 | backend 未就绪或已退出：`docker compose logs backend`、`docker compose ps`；确认 `backend` 健康后重试 |
| 市场行情/研报/指标/日历/公众号/Twitter/期货页面报错、接口空或 500 | 未初始化 SQLite 索引（库内无表）。执行 `docker compose --profile init run --rm data-init`，脚本幂等可重复执行 |
| `data-init` 研报步骤打印「目录枚举不完整」或跳过若干文件 | Docker Desktop 的 Windows 绑定挂载在目录内存在超过 255 字节的文件名时，目录枚举返回 EIO。导入脚本会自动改用 `summaries_tags.json` 的文件名清单补齐，跳过项多为文件名超过 255 字节（Linux `NAME_MAX`）的文件（本数据集 2 个），容器内按路径也无法读取；其余研报正常导入且退出码为 0。如需全部收录，请在宿主机把这两个文件重命名到 ≤255 字节后重跑 |
| 页面无数据、接口返回空数组 | `DATA_HOST_DIR` 未指向真实数据目录，或目录结构不符；`docker compose exec backend ls /app/data` 检查 |
| 首次打开资讯页很慢 | `新闻/无标题.csv` 与 31 MB 的 `科技.csv` 会在后台构建 SQLite 索引（`backend_cache` 卷），构建完成后恢复正常 |
| `db-init` 提示“跳过建表” | 属预期保护：表已存在。确需重建用 `ALLOW_REINIT=1` |
| `db-init` 报 `syntax error: unexpected ...` 或 `\r` | 脚本被 Windows 以 CRLF 检出。`.gitattributes` 已固定 `*.sh` 为 LF，可 `git checkout -- docker/db-init` 重新检出 |
| MinIO 镜像拉取失败（`manifest unknown` / 404） | 官方社区镜像 `minio/minio` 已下架。保留默认的 `bitnamilegacy/minio` 镜像，或把 `.env` 的 `MINIO_IMAGE` 指向自有镜像仓库，并同步确认数据卷挂载点为 `/bitnami/minio/data` |
| MinIO 健康检查一直 unhealthy | 镜像内没有 `curl` 时会出现。改用 `["CMD-SHELL", "mc ready local || exit 1"]`，或换成自带 `curl` 的 MinIO 镜像 |
| ClickHouse 启动失败/被杀 | 内存不足或 `nofile` 受限；关闭其他大内存服务，或在 Docker Desktop 提高内存上限 |
| `docker compose` 命令不存在 | 安装 Docker Desktop（或用 Compose v2 插件），确认 `docker compose version` 可用 |

## API 文档与实时能力

### 接口文档地址

| 入口 | 地址 |
| --- | --- |
| Swagger UI | http://localhost:8080/docs （经 nginx）或 http://127.0.0.1:8000/docs |
| ReDoc | http://localhost:8080/redoc |
| OpenAPI JSON | http://localhost:8080/openapi.json |

所有 4xx/5xx 统一返回 `{code, message, field_errors}`，`code` 为稳定错误码；OpenAPI 中每个业务接口均已声明
400/401/403/404/429/500 的 `ErrorResponse` 结构与错误码说明。除既有 20 个数据接口外，本次新增：

| 接口 | 说明 |
| --- | --- |
| `GET /health` | 存活探针，不校验令牌、不计入限流 |
| `POST /api/v1/auth/token` | 登录换取 JWT |
| `GET /api/v1/auth/me` | 查询当前身份与角色 |
| `GET /api/v1/admin/status` | 数据源文件状态、限流开关、WS 连接数（仅 admin） |
| `WS /api/v1/ws/market` | 实时行情推送（WebSocket，不在 OpenAPI 中展示） |
| `POST /api/v1/pipeline/tasks` | 提交批量回放任务（异步；页面不暴露，供 CLI/接口补算历史） |
| `GET /api/v1/pipeline/tasks` `/tasks/{id}` | 任务状态、重试次数与实测耗时 |
| `GET /api/v1/pipeline/state/latest` `/states` | 最新市场状态快照与历史序列 |
| `GET /api/v1/pipeline/alerts` | 预警事件列表（支持 `level`、`trade_date` 过滤） |
| `POST /api/v1/pipeline/demo/seed` `DELETE /api/v1/pipeline/demo` | 生成 / 清理确定性演示行情 |

### 内部工具：宏观事件人工标注（默认关闭，非客户功能）

该标注工作台只供内部研发/投研团队使用，**不属于客户交付功能**，默认 `false` 时不注册
路由、不显示入口，客户版无需关心。规范细节见 [docs/macro-annotation-spec.md](docs/macro-annotation-spec.md) 第 9 节。

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `INTERNAL_ANNOTATION_ENABLED` | `false` | 后端开关；关闭时 `/api/v1/macro-annotation/*` 一律 404 `INTERNAL_FEATURE_DISABLED` |
| `VITE_INTERNAL_ANNOTATION_ENABLED` | `false` | 前端构建开关；关闭时导航不出现“事件标注（内部）” |
| `ANNOTATION_DB_PATH` | 空（`<data>/.annotation-index/annotation.db`） | 标注、审核历史、模型产物库；关闭开关不删除数据 |

内部环境启用：

```powershell
# .env
INTERNAL_ANNOTATION_ENABLED=true
VITE_INTERNAL_ANNOTATION_ENABLED=true
AUTH_ENABLED=true
AUTH_USERS=alice:pwd:analyst,bob:pwd:admin
JWT_SECRET=<openssl rand -hex 32>
```

重新构建启动（compose 会自动把两个开关透传给 backend 与前端构建参数）：

```powershell
docker compose up -d --build
```

流程：`analyst` 登录 → “事件标注（内部）” → 逐条选标签、写依据 → 保存草稿/提交复核 →
`admin` 复核确认/退回/驳回/仲裁 → `POST /api/v1/macro-annotation/models/train` 训练
（仅读取 `confirmed` 标签，产出候选版本，需显式 `activate`）。

前端没有登录页，内部标注接口从 `localStorage.token` 读取 JWT：先调用 `POST /api/v1/auth/token`
拿到 `access_token`，在浏览器控制台执行 `localStorage.setItem('token','<access_token>')` 后刷新。
未登录访问标注页会直接显示后端 401“该数据需要访问令牌”，不会展示任何标注数据。

### 认证与权限（JWT）

默认 `AUTH_ENABLED=false`：匿名可读全部数据（等价 admin），便于本地演示与前端直接联调。
开启认证只需在 `.env` 中设置：

```ini
AUTH_ENABLED=true
AUTH_USERS=admin:强密码A:admin,analyst:强密码B:analyst,viewer:强密码C:viewer
JWT_SECRET=至少32位随机字符串
ACCESS_TOKEN_EXPIRE_MINUTES=120
```

口令在进程启动时用 PBKDF2-SHA256（12 万次迭代 + 随机盐）推导为哈希驻留内存，仓库与镜像内不保存明文。
令牌为 HS256 JWT（`iss=fund-archive-api`），过期返回 `TOKEN_EXPIRED`，伪造返回 `INVALID_TOKEN`。
代码与 `.env.example` 中**没有任何默认账号或默认签名密钥**，认证开启前必须自行配置 `AUTH_USERS` 与 `JWT_SECRET`；两者缺失时登录接口全部返回 401，并在启动日志给出告警。

```powershell
# 1. 登录（用户名/密码为你在 AUTH_USERS 中配置的值）
$body = @{ username = "analyst"; password = "<你的密码>" } | ConvertTo-Json
$token = (Invoke-RestMethod -Method Post -Uri http://localhost:8080/api/v1/auth/token `
          -ContentType "application/json" -Body $body).access_token

# 2. 携带令牌访问
Invoke-RestMethod -Uri http://localhost:8080/api/v1/twitter/posts `
  -Headers @{ Authorization = "Bearer $token" }
```

### 密钥与敏感信息

- 真实凭据只放两处：根目录 `.env`（容器）与 `backend/.env`（本地开发），两者均被 `.gitignore` 忽略，且 `backend/.dockerignore` 保证 `.env` 不进入镜像。
- 记录与轮换登记统一放在 `local-secrets/`：`credentials.example.md` 可提交（仅变量名与用途），`credentials.md` 保存实际值且被忽略。
- 仓库及全部历史提交中未发现明文密钥；若后续有密钥被写入提交、日志或截图，应视为泄露并立即轮换。
- `.gitignore` 已覆盖 `.env*`、`*.pem`、`*.key`、`*.p12`、`*.pfx`、`*.jks`、`*.db`、`*.sqlite*`、`*.log`、`secrets/`、`local-secrets/credentials.md`。

角色权限矩阵（认证开启时；未登录一律 401）：

| 数据 / 能力 | viewer | analyst | admin |
| --- | :---: | :---: | :---: |
| 行情、新闻、摘要列表、情绪、指标、日历、期货 | ✅ | ✅ | ✅ |
| Twitter / 科技资讯、公众号原文 | ❌ 403 | ✅ | ✅ |
| 研报摘要正文 `GET /api/v1/summaries/{name}` | ❌ 403 | ✅ | ✅ |
| `GET /api/v1/admin/status` | ❌ 403 | ❌ 403 | ✅ |

### 限流策略

- 算法：令牌桶。每个身份桶容量 `RATE_LIMIT_BURST`（默认 30），按 `RATE_LIMIT_PER_MINUTE`（默认 120）/60 每秒匀速补充。
- 身份：优先取 JWT 的 `sub`，未携带令牌时取 `X-Forwarded-For` 首个地址（nginx 已注入），否则取连接 IP。
- 所有 `/api/*` 响应带 `X-RateLimit-Limit`、`X-RateLimit-Burst`、`X-RateLimit-Remaining`、`X-RateLimit-Reset`（秒）。
- 超限返回 `429`、`code=RATE_LIMITED` 与 `Retry-After`；`/health`、`/docs`、`/redoc`、`/openapi.json` 与 WS 握手不计入。
- 当前为单进程内存实现（uvicorn 单 worker），多副本部署需替换为 Redis 共享计数。

### WebSocket 实时行情

地址：`ws://localhost:8080/api/v1/ws/market`；认证开启时追加 `?token=<JWT>`（浏览器无法自定义请求头，故走查询串）。

```javascript
const socket = new WebSocket('ws://localhost:8080/api/v1/ws/market')
socket.onmessage = (event) => {
  const frame = JSON.parse(event.data)
  if (frame.type === 'hello') {
    socket.send(JSON.stringify({ action: 'subscribe', assets: ['沪深300', 'COMEX黄金期货'], interval: 5 }))
  }
  if (frame.type === 'snapshot') console.log(frame.items, frame.alerts)
  if (frame.type === 'alert') console.warn(frame.message)
}
socket.onclose = () => setTimeout(() => location.reload(), 3000) // 示例；前端已内置指数退避重连
```

| 方向 | 帧 | 说明 |
| --- | --- | --- |
| C→S | `{"action":"subscribe","assets":["..."],"interval":5}` | 最多 `WS_MAX_ASSETS`（默认 10）个标的，间隔 1–60 秒 |
| C→S | `{"action":"unsubscribe"}` / `{"action":"status"}` / `{"action":"ping"}` | 退订 / 查询连接状态 / 心跳 |
| S→C | `{"type":"hello",...}` | 建连后首帧，含协议版本、间隔、预警阈值 |
| S→C | `{"type":"subscribed","assets":[...],"unknown":[...]}` | 订阅结果，未知标的在 `unknown` 中返回 |
| S→C | `{"type":"snapshot","items":[...],"alerts":[...],"missing":[...]}` | 最新价、日变动、异动预警 |
| S→C | `{"type":"pipeline","state":{...},"alerts":[...]}` | 最新市场状态与最近 5 条预警（已落库状态时随每次推送附带） |
| S→C | `{"type":"heartbeat"}` / `{"type":"pong"}` / `{"type":"status"}` | 无订阅时的保活帧 |
| S→C | `{"type":"error","code":"INVALID_MESSAGE"}` | 非法 JSON / 非法参数 / 未知操作 |

预警规则：标的相对上一交易日的涨跌幅绝对值 ≥ `WS_ALERT_THRESHOLD`（默认 3%）时进入 `alerts`，
同一标的 300 秒内只提醒一次。异常与重连约定：鉴权失败关闭码 `4401`，服务端内部异常 `1011`；
前端 [useMarketSocket.ts](frontend/src/composables/useMarketSocket.ts) 实现了 1s→30s 指数退避 + 抖动重连、
25 秒心跳、重连后自动重订阅，并在「市场监控」页展示连接状态。

### 市场状态与风险预警流水线

#### 现状盘点：哪些是真实计算，哪些只是静态数据

| 环节 | 现状 | 性质 |
| --- | --- | --- |
| 数据接入 | `data/目标资产价格变量` 的 Excel → `app/scripts/import_market.py` → `market.db`（39 个资产、日频、至 2026-04-30） | 真实 ETL，但只在 `--profile init` 的 `data-init` 中执行一次 |
| 行情接口 | `/api/v1/market/*` 从 `market.db` 读取，比值/利差/排名按序列实时折算 | 真实计算 |
| ETL 数仓 | `data‑etl/` 写入 MySQL / ClickHouse / MinIO | 真实，但 backend 运行时不读这些库 |
| 消息/任务处理 | 无 Kafka / 无队列，FastAPI 同步直读 SQLite | **缺失** |
| 特征计算 | 后端无；`StateQuadrantPanel.vue` 在浏览器里算 40 日趋势×波动 | **前端展示** |
| 市场状态识别 | 无后端结论，仅前端象限散点 | **前端展示** |
| 风险预警 | WS 只推「较上一交易日涨跌幅 ≥ 阈值」；波动率异常在前端用接口序列现算，刷新即丢 | 部分真实、**无落库** |
| API / 实时推送 | REST + WS 已有，但无状态/预警数据可推 | 仅行情 |

因此本次补齐的链路是：**任务队列 → 特征 → 状态 → 预警 → 落库 → REST/WS → 前端**，
并复用既有 `market.db`、`/api/v1/market/*`、`/api/v1/ws/market` 和「市场监控」页面。

#### 链路与组件

```
market.db(行情) ──读──▶ PipelineWorker(后台线程)
                          ├─ 每 0.5s 领取 pipeline_tasks 任务（批量回放，可选）
                          └─ 每 60s 实时评估最新一根 bar（run_live_once）
                              │  特征计算 features.py（纯函数）
                              │  状态识别 regime.py（趋势投票 + 波动中位数）
                              │  预警生成 alerts.py（4 条规则 + 5 日冷却）
                              ▼
                        state.db(任务/状态/预警) ──▶ REST /api/v1/pipeline/*
                                                 └▶ WS pipeline 帧（随行情推送）
                                                 └▶ 前端「市场状态识别」面板（只读）
```

实时评估的触发方式是**后台定时**，不依赖页面操作：worker 每 `PIPELINE_LIVE_INTERVAL_SECONDS`
（默认 60s，设为 0 可关闭）读取最新行情，若 `as_of + 各资产最新收盘价` 组成的签名与库中最新状态一致
就直接跳过（实测跳过路径约 2 ms），否则重算状态与预警并单事务落库，随后由既有 WebSocket 推送
`pipeline` 帧。因此「行情新增一根 bar → 状态/预警更新」是自动完成的。

`app/main.py` 为 root logger 挂了一个 INFO handler（uvicorn 只配置自己的 logger，业务日志默认会被丢弃），
因此 worker 启停、每次实时评估的状态/预警/耗时、任务失败原因都会输出到容器 stdout，
`docker compose logs backend` 可直接看到。

新增代码全部在 `backend/app/pipeline/`：`store.py`（任务队列与落库）、`source.py`（读行情）、
`features.py`、`regime.py`、`alerts.py`（纯计算）、`worker.py`（后台处理）、`api.py`（接口）、
`demo.py`（可复现演示数据）。前端新增 `components/MarketStatePanel.vue`、`api/pipeline.ts`、
`types/pipeline.ts`，并在 `useMarketSocket` 中解析 `pipeline` 帧。

#### 预警查询接口（复用并扩展 `/api/v1/pipeline/alerts`）

| 参数 | 类型 | 说明 |
| --- | --- | --- |
| `start_date` / `end_date` | `YYYY-MM-DD` | 起止日期（含端点）；与 `trade_date` 可同时使用 |
| `trade_date` | `YYYY-MM-DD` | 单日快捷筛选（兼容旧调用） |
| `level` | `warning` / `high` | 风险级别 |
| `asset` | string | 资产名（`scope`）精确过滤；市场级事件为 `MARKET` |
| `rule` | `PRICE_MOVE` / `VOL_SPIKE` / `DRAWDOWN` / `STATE_SHIFT` | 规则 |
| `limit` / `offset` | int | 分页，`limit ≤ 500`（默认 50） |
| `order` | `date` / `risk` | 默认日期倒序；`risk` 为风险级别优先、再日期倒序 |

响应在原有 `items/total` 上增加：`filtered_total`（当前筛选数；`total` 始终是全库数）、
`range`（`min_date/max_date/latest_date/assets/trading_dates`，来自库内真实日期，前端据此限制可选日期）、
`summary`（`high/warning/assets/days/by_rule/top_assets/peak_date/peak_count/previous_total` 服务端聚合）。
日期校验：格式非法、`start_date > end_date`、跨度超过 1830 天分别返回
`400 PIPELINE_INVALID_DATE_RANGE` / `400 PIPELINE_RANGE_TOO_LARGE`。筛选命中
`(scope, trade_date)`、`(level, trade_date)` 与原有 `(trade_date DESC, id DESC)` 索引，聚合在 SQL 内完成，
不会把全量历史事件拉到浏览器。

前端「市场监控」页默认展示行情走势，其上方是紧凑的「预警与风险」概况（事件总数/级别/资产/最高风险日等），
展开后可切换单日/区间、近 7/30/100 个有数据交易日、自定义起止、级别与资产筛选；点击事件行会切到行情走势并
定位到触发日期，定位失败会给出提示。筛选状态写入 URL query（`alertMode`/`from`/`to`/`level`/`scope`；
栏目为 `section`/`view`/`asset`），刷新可恢复、链接可分享、支持前进后退。右上角「异动监测」悬浮窗保留，
其数据由落库预警、WebSocket 价格异动与本地滚动波动率事件按业务键（`rule|scope|trade_date`）合并去重。

#### 为什么不引入 Kafka / Flink

1. **数据规模不匹配**：39 个资产 × 约 3000 个交易日 ≈ 12 万行，日增量 39 行。Kafka broker 与
   Flink JobManager/TaskManager 都是常驻集群（合计内存 >1.5 GB），为每日几十行数据引入两套有状态
   服务，运维成本远高于收益。
2. **计算形态不需要流式语义**：特征是单序列窗口函数，回放按 bar 串行推进；实测单 bar 处理
   p50 1.4 ms（见下），没有事件乱序、事件时间窗口、跨流 join 或 exactly-once 需求——重复回放
   本身就是幂等的（状态按 `trade_date` 覆盖、预警按 `(scope, rule, trade_date)` 唯一）。
3. **没有运行时可依赖**：现有 `docker-compose.yml` 只有 MySQL / ClickHouse / MinIO，backend 与
   `data‑etl` 中没有任何 Kafka/Flink 引用；新增 broker 还会带来 kraft/zk、分区、消费位点与
   监控的额外运维。
4. **替代实现已满足「消息/任务处理 + 定时计算」语义**：`state.db` 的 `pipeline_tasks` 表就是持久消息队列
   （`pending/running/succeeded/failed` + `attempts` + `max_attempts`），worker 用
   `BEGIN IMMEDIATE` 事务原子领取，多 uvicorn worker 并发下同一任务只会被处理一次（实测 3 个任务
   分别落在 3 个进程，`attempts` 全为 1）。失败自动退避重试，超过次数置 `failed` 并记录错误。
   实时预警不需要额外组件：同一个 worker 线程按固定间隔调用 `run_live_once()` 即可（实测单次 3.4 ms、
   跳过路径 2.0 ms），无状态、无 checkpoint、无背压问题。
   若后续接入分钟级 tick 或多机部署，只需把 `worker.py` 的 `_drain` 换成 Kafka consumer、
   把 `PipelineStore` 换成共享数据库，算法模块（features/regime/alerts）无需改动。

**没有引入任何未被调用的依赖**：`backend/requirements.txt` 未新增一行，Kafka/Flink 也未加入 compose。

#### 数据、频率、窗口、状态标签与预警规则

| 项 | 取值 |
| --- | --- |
| 数据来源 | `market.db` 的 `market_series`（与行情接口同一份 SQLite），默认回放 10 个核心风险资产 |
| 计算频率 | 日频。**实时模式（默认）**：worker 每 `PIPELINE_LIVE_INTERVAL_SECONDS`（默认 60 s）评估最新一根 bar，行情未变化则跳过；**批量模式（可选）**：`POST /pipeline/tasks` 按最近 120 个交易日回放补算历史 |
| 特征窗口 | `ret_1d/ret_5d/ret_20d`；`vol_20`＝20 日收益率标准差 × √252；`vol_pct_120`＝当前 `vol_20` 在最近 120 个 `vol_20` 观测中的分位（<60 个观测不出值）；`ma_gap_20`；`drawdown_60`；市场级 `breadth_20`＝20 日上涨资产占比 |
| 趋势标签 | `ret_20d ≥ +3%` → 上行；`≤ -3%` → 下行；其余 → 震荡 |
| 波动档位 | `vol_pct_120 ≥ 80` → 高；`≤ 40` → 低；其余 → 中 |
| 单资产标签 | `{trend}_{vol_bucket}_vol`，共 9 种，如 `bull_high_vol` |
| 市场标签 | 核心资产趋势投票最高票 ≥ 60%（10 个资产即 6/10、6 个即 4/6），波动档位取中位数；趋势不足共识 → `mixed`；`confidence`＝趋势最高票占比 |
| 预警规则 | `PRICE_MOVE`：`|ret_1d|` ≥ 3% warning / ≥ 5% high；`VOL_SPIKE`：`vol_pct_120` ≥ 90 warning / ≥ 97 high（需 ≥60 个波动观测）；`DRAWDOWN`：`drawdown_60` ≤ -10% warning / ≤ -20% high；`STATE_SHIFT`：稳定状态（非 mixed）之间切换，切入「下行 · 高波动」为 high |
| 冷却 | 同一「对象 + 规则」5 个交易日内只触发一次（按 bar 序号，不是墙钟）；入库另有唯一约束兜底 |

#### 演示数据与操作步骤

演示行情由 `app/pipeline/demo.py` 生成：固定种子 `20260430`、6 条 `DEMO-` 前缀序列、400 个交易日，
路径包含「上行低波 → 上行高波 → 下行高波（含单日跳空）→ 震荡低波」，因此可稳定触发四类预警。
资产 `status='demo'`，不会出现在 `/api/v1/market/assets` 里，可用 `DELETE /api/v1/pipeline/demo` 清理。

```powershell
# 0) 首次部署（重建带流水线代码的镜像）
docker compose up -d --build backend frontend

# 1) 实时预警：启动即生效，无需任何操作；等待一个评估周期（默认 60 s）后查询
Invoke-RestMethod http://localhost:8080/api/v1/pipeline/state/latest
Invoke-RestMethod "http://localhost:8080/api/v1/pipeline/alerts?limit=10"
docker compose logs backend --tail 20        # 可见「实时评估：<日期> <状态>（置信度 x），触发预警 n 条 / 新增 m 条，耗时 x ms」
# 评估间隔可调：PIPELINE_LIVE_INTERVAL_SECONDS=60（0 表示关闭，只保留批量回放）

# 2) 可选：批量回放最近 120 个交易日（补算历史状态序列，页面不暴露）
$body = @{ task_type = "replay"; bars = 120 } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://localhost:8080/api/v1/pipeline/tasks `
  -ContentType "application/json" -Body $body
Invoke-RestMethod http://localhost:8080/api/v1/pipeline/tasks/1

# 3) 演示数据：写入 → 用它回放 → 清理
$seeded = Invoke-RestMethod -Method Post "http://localhost:8080/api/v1/pipeline/demo/seed?days=400"
$payload = @{ task_type = "replay"; bars = 120; assets = $seeded.assets; core_assets = $seeded.assets } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://localhost:8080/api/v1/pipeline/tasks `
  -ContentType "application/json" -Body $payload
Invoke-RestMethod -Method Delete http://localhost:8080/api/v1/pipeline/demo
```

容器内也可直接跑 CLI：

```bash
docker compose exec backend python -m app.pipeline.demo            # 写入演示行情
docker compose exec backend python -m app.pipeline.demo --clean    # 清理
```

前端：打开 http://localhost:8080 「市场监控」页默认是行情走势；图表上方为「预警与风险」工作区
（概况 + 可展开的单日/区间筛选与紧凑事件列表），页面底部保留只读的「市场状态识别」面板。工作区与面板
都没有任何提交/回放按钮，数据由后台定时评估产生；首次评估完成前显示「等待后台首次评估最新行情」。
WS 已连接时，每个推送周期会额外收到 `pipeline` 帧用于实时刷新。演示数据只在命令行/接口层提供，不在页面
暴露写入入口，避免误操作覆盖真实状态。

#### 实测结果（本机 Docker Desktop / Windows，4 个 uvicorn worker）

以下为本机实际运行（本机 Docker Desktop / Windows，4 个 uvicorn worker）测得的数值；回放类指标在
独立临时容器（端口 8010、独立 state 库）测得，实时评估耗时在运行中的 `backend` 容器内用临时 state
库测得（未写入生产 `state.db`）：

| 指标 | 实测 |
| --- | --- |
| 单任务回放 120 根 bar（10 个真实核心资产） | 任务总耗时 **204 ms**；单 bar p50 **1.33 ms**、p95 **2.35 ms**、max 17.3 ms |
| 提交接口 `POST /tasks`（冷启动首请求） | 401.5 ms；之后 314–2 638 ms（3 个任务同时提交时容器 CPU 争用） |
| 客户端 POST → 任务完成 | 1 232 ms（含 200 ms 轮询粒度与首请求冷启动） |
| 3 个任务并发（4 worker） | 任务耗时 176 / 189 / 3 707 ms：三进程同时写同一 SQLite 时其中一个任务出现锁等待（单 bar max 753 ms、p95 36.5 ms）；`attempts` 均为 1，分别由 pid 9 / 10 / 11 处理；重复回放新增预警 **0** 条（幂等） |
| 最新状态（2026-04-30） | `bull_mid_vol`，置信度 0.8（8/10 上行），`breadth_20` 0.8；回放区间 2026-01-01 ~ 2026-04-30 |
| 预警 | 120 个交易日内 174 条：`VOL_SPIKE` 75、`PRICE_MOVE` 49、`DRAWDOWN` 41、`STATE_SHIFT` 9；warning 110 / high 64。最新几条：WTI 原油 60 日回撤 11.5%、WTI 单日 +3.04%、状态由「上行 · 高波动」切至「上行 · 中波动」 |
| 演示数据回放 | 180 条预警，p50 0.9 ms / p95 1.18 ms，任务耗时 114 ms，末态 `bull_low_vol`（置信度 1.0） |
| **实时评估单次（10 个核心资产 × 205 根 bar 读取，签名不同 → 重算落库）** | 5 次独立测试：**3.36 / 3.36 / 3.54 / 36.35 / 103.52 ms**（第 1 次为进程内首次加载，此后热态约 3.4 ms；103.5 ms 为唯一一次磁盘/GC 抖动） |
| **实时评估跳过路径（签名未变化）** | 连续 3 次调用均值 **1.98 ms**（仅读 205 根 bar + 一次 `latest_state` 查询，不写库） |
| **实时评估端到端（生产容器，删掉最新状态行后等下一个周期）** | worker 在 13:15:51 自动补回 `2026-04-30` 状态（`computed_at` 由 13:13:50 更新为 13:15:51，`task_id=null`），日志：`实时评估：2026-04-30 bull_mid_vol（置信度 0.80），触发预警 1 条 / 新增 0 条，耗时 5.2 ms` |
| **实时评估实际落库结果** | 生产容器自动评估写入 `trade_date=2026-04-30`、`task_id=null`、`label=bull_mid_vol`、置信度 0.8、`breadth_20` 0.8、10 个资产；`details.signature` 存在，重复评估不再写库 |
| `GET /market/assets`（39 资产） | 首次 792.5 ms（冷启动），后续为缓存读数 |
| `GET /state/latest` | 首次 73.6 ms；`GET /alerts?limit=5` 5.9 ms；`GET /states?limit=500` 25.0 ms |
| WS `snapshot → pipeline` 帧间隔 | 1.1 / 1.3 / 1.1 ms（推送间隔按订阅的 1 s） |

说明：状态序列中会出现 `mixed`，表示当日核心资产没有形成 60% 的趋势共识，这是规则的真实输出；
`STATE_SHIFT` 只在两个稳定状态之间切换时触发，跳过 `mixed` 过渡日。

#### 测试

```powershell
cd backend
python -m pytest tests/test_pipeline_features.py tests/test_pipeline_regime.py `
  tests/test_pipeline_alerts.py tests/test_pipeline_store.py `
  tests/test_pipeline_worker.py tests/test_pipeline_api.py -q
```

覆盖：窗口与分位计算、数据不足兜底、趋势/波动阈值、市场共识与中位数、四类预警分级与 5 日冷却、
任务原子领取/失败重试/幂等入库、单事务写 bar、后台线程消费队列、实时评估（首次落库 → 行情未变
跳过 → 价格变化后重算）、API 契约（400/404/422）与真实数据流（种子 → 回放 → 状态/预警落库 → 查询）。

### GraphQL 评估结论

**不引入 GraphQL，也不提供空的 `/graphql` 端点。** 依据当前项目形态：

1. 全部接口是「只读、固定字段」的数据查询，没有多端字段裁剪或聚合需求，REST + `response_model` 已能保证契约与文档；
2. 实时更新已由 WebSocket 覆盖，GraphQL Subscription 属于重复建设；
3. 现有 JWT 权限按数据集/路由粒度控制，GraphQL 会绕开路由级依赖，需要在 resolver 层重建权限、限流与错误码映射；
4. 引入 schema、N+1 数据装配与持久查询缓存的维护成本高于收益。

若后续出现「多页面自定义字段组合、跨数据源聚合」需求，再以独立网关方式评估，不影响现有 REST 契约。

### 测试

```powershell
cd backend
python -m pytest tests/test_auth_api.py tests/test_rate_limit.py tests/test_realtime_ws.py tests/test_app_integration.py -q
```

新增用例覆盖：登录成功/失败/参数校验、令牌过期与伪造、匿名 401、viewer 403、analyst/admin 放行、
限流触发与响应头、身份隔离、WS 握手/订阅/快照/预警/心跳/非法消息/鉴权拒绝、OpenAPI 错误契约。
`tests/test_data_cleaning.py` 等 4 个历史用例依赖仓库同级的真实 `data/` 目录，本地无数据时会失败（容器内 `/app/data` 挂载后可跑）。

## 性能测试

测试脚本、原始 JSON 结果与分析见 [perf/README.md](perf/README.md)，可用 `python perf/run_all.py --workers 4` 一键复现。
本机实测（4 worker、10 并发混合接口）：吞吐 154 req/s，P95 402 ms；单 worker 同场景仅 3.3 req/s，
因此镜像默认 `UVICORN_WORKERS=4`（可在 `.env` 调整）。WebSocket 首帧推送 P95 约 2–26 ms。

## 本地开发（不使用容器）

后端（默认 http://127.0.0.1:8000）：

```bash
cd backend
pip install -r requirements.txt
cp .env.example .env    # 填写 MYSQL_* 连接信息
uvicorn app.main:app --reload --port 8000
```

前端（默认 http://localhost:5173，Vite 可能只监听 IPv6，用 `localhost` 访问）：

```bash
cd frontend
npm install
cp .env.example .env    # VITE_API_BASE_URL 指向后端地址
npm run dev
```

后端默认允许 `http://localhost:5173`、`http://127.0.0.1:5173` 跨域，可用 `CORS_ALLOW_ORIGINS`（逗号分隔）覆盖。

## 小组分工
- A：数据ETL、数据库、中间件环境
- B：后端业务开发、OpenSpec需求文档
- C：前端页面、数据看板

## TRAE竞赛规则
每次开启新会话，先执行绑定指令
`/efficiency-bind REQ-001-子任务名称`
开发完成执行上传
`/efficiency-upload`
查看状态
`/efficiency-status`
