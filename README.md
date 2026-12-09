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
cp .env.example .env      # 必须：至少修改 MYSQL_PASSWORD / CLICKHOUSE_PASSWORD / MINIO_SECRET_KEY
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
| 页面无数据、接口返回空数组 | `DATA_HOST_DIR` 未指向真实数据目录，或目录结构不符；`docker compose exec backend ls /app/data` 检查 |
| 首次打开资讯页很慢 | `新闻/无标题.csv` 与 31 MB 的 `科技.csv` 会在后台构建 SQLite 索引（`backend_cache` 卷），构建完成后恢复正常 |
| `db-init` 提示“跳过建表” | 属预期保护：表已存在。确需重建用 `ALLOW_REINIT=1` |
| `db-init` 报 `syntax error: unexpected ...` 或 `\r` | 脚本被 Windows 以 CRLF 检出。`.gitattributes` 已固定 `*.sh` 为 LF，可 `git checkout -- docker/db-init` 重新检出 |
| MinIO 镜像拉取失败（`manifest unknown` / 404） | 官方社区镜像 `minio/minio` 已下架。保留默认的 `bitnamilegacy/minio` 镜像，或把 `.env` 的 `MINIO_IMAGE` 指向自有镜像仓库，并同步确认数据卷挂载点为 `/bitnami/minio/data` |
| MinIO 健康检查一直 unhealthy | 镜像内没有 `curl` 时会出现。改用 `["CMD-SHELL", "mc ready local || exit 1"]`，或换成自带 `curl` 的 MinIO 镜像 |
| ClickHouse 启动失败/被杀 | 内存不足或 `nofile` 受限；关闭其他大内存服务，或在 Docker Desktop 提高内存上限 |
| `docker compose` 命令不存在 | 安装 Docker Desktop（或用 Compose v2 插件），确认 `docker compose version` 可用 |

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
