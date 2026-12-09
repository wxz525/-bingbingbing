# 性能测试报告（可复现）

> 本目录所有数字均为**本机实测**，未引用任何外部目标值。若某项未测量，均明确标注。
> 测试脚本：`rest_bench.py`、`ws_bench.py`、`page_load.py`、编排器 `run_all.py`（均随仓库提交）。

## 1. 测试工具与方法

未引入 JMeter/Gatling（本机未安装，且需要额外 JVM 环境），改用**纯 Python 标准库压测脚本**，
保证任何机器上 `python perf/run_all.py` 即可复现，且脚本、原始 JSON 结果全部入库。

| 工具 | 用途 |
| --- | --- |
| `perf/rest_bench.py`（标准库，多线程 keep-alive） | REST 平均/P95/P99 延迟与吞吐 |
| `perf/ws_bench.py`（websockets，后端镜像内置） | WebSocket 首帧推送延迟、间隔抖动、RTT、断线数 |
| `perf/page_load.py`（标准库） | 首页 HTML 与 JS/CSS 的连接/TTFB/总耗时、传输量 |
| `perf/run_all.py` | 启动独立被测容器、采集环境/数据量、并发压测、`docker stats` 采样、生成 summary.md |

**测量口径**：

- REST/WS 客户端运行在**同一 Docker 网络**的一次性容器中（`perf-backend:8000`），
  避免 Windows 端口转发影响；前端页面测量走宿主机 → nginx `localhost:8080`。
- 被测后端为独立容器 `perf-backend`，与正式栈共用镜像与数据卷，
  **关闭限流与认证**（否则 120 次/分钟限流会先于服务瓶颈触发）。
- 每个场景先预热 5 秒（不计入统计），REST 依次测 1/10/50 并发。
- WebSocket 帧内 `ts` 为秒级字符串，不能作为高精度时间戳，
  因此推送延迟用「subscribe → 首帧 snapshot」的客户端耗时衡量，另记录 ping RTT 与推送间隔抖动。

## 2. 测试环境与数据量

- 宿主机：Windows 11 + Docker Desktop，WSL2 虚拟机 **18 vCPU / 15.35 GiB**
- Docker Engine 29.10.1，Compose v5.8.1，后端镜像 `bingbingbing-backend:local`（Python 3.12-slim）
- 数据库：MySQL 5 张表、ClickHouse 12 张表（仅 ETL 使用，运行接口读 SQLite）
- 运行数据：行情资产 **39** 个、新闻 **900,704** 条、研报 **863** 条、宏观指标 **9,120** 个、
  日历 **15,120** 条、期货 **1,924** 条、Twitter **36,903** 条、公众号 **2,729** 篇
- SQLite：news 688.9 MiB、calendar 68.9 MiB、twitter 38.9 MiB、market 34.2 MiB、
  indicator 19.6 MiB、wechat 6.7 MiB、reports 6.5 MiB、futures 0.3 MiB
- 混合接口：`/market/assets`、`/market/series/{name}`、`/news?page_size=20`、
  `/economic-indicators?limit=50`、`/summaries?page_size=20`

## 3. 实测结果

### 3.1 REST API（混合接口）

| 场景 | worker | 请求数 | 吞吐(req/s) | avg(ms) | P95(ms) | P99(ms) | 连接错误 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| c1（20s） | 1 | 2017 | 100.89 | 12.38 | 21.86 | 66.78 | 0 |
| c10（30s） | 1 | 106 | **3.30** | 3429.51 | 14052.11 | 14510.53 | 0 |
| c50（30s） | 1 | 94 | 1.63 | 8097.03 | 24689.39 | 26681.30 | 69 |
| c1（20s） | 4 | 2101 | 105.13 | 11.89 | 20.59 | 66.67 | 0 |
| c10（30s） | 4 | 4652 | **154.06** | 75.48 | 401.78 | 477.65 | 0 |
| c50（30s） | 4 | 723 | 21.59 | 2543.74 | 9480.91 | 14734.08 | 0 |

结论：**4 worker 使 10 并发吞吐提升约 47 倍、50 并发提升约 13 倍且消除连接错误**；
50 并发在 4 worker 下仍出现秒级排队，瓶颈未完全消除（见第 5 节）。

### 3.2 WebSocket 推送

| 场景 | 客户端 | 首帧快照 P95(ms) | ping RTT P95(ms) | 推送间隔抖动 avg(ms) | 断线 |
| --- | ---: | ---: | ---: | ---: | ---: |
| ws1（改进前，缓存过期） | 1 | 13472.21 | 471.07 | 51.67 | 0 |
| ws20（缓存已热） | 20 | 51.86 | 1.63 | 17.52 | 0 |
| ws1（预热 + TTL 300s） | 1 | **2.12** | 3.23 | 19.14 | 0 |
| ws20（预热 + TTL 300s） | 20 | **25.93** | 1.75 | 21.61 | 0 |

### 3.3 前端页面加载（HTTP 传输层）

- 首页 HTML：avg **13.78 ms**、P95 **24.92 ms**（465 bytes，gzip 已开启）
- 首屏静态资源 2 个，合计 **567.4 KiB**（JS + CSS）
- **FCP/LCP 等浏览器渲染指标：未测量**（本机无浏览器性能采集工具，不以 HTTP 指标冒充渲染指标）

### 3.4 服务端资源占用（被测后端容器，`docker stats` 采样）

| 场景 | worker | CPU 平均 | CPU 峰值 | 内存峰值 |
| --- | ---: | ---: | ---: | ---: |
| REST c1 | 1 | 84.37% | 96.61% | 85.8 MiB |
| REST c10 | 1 | 160.43% | 182.45% | 131.9 MiB |
| REST c50 | 1 | 175.39% | 191.59% | 265.7 MiB |
| REST c1 | 4 | 89.89% | 97.94% | 312.0 MiB |
| REST c10 | 4 | 471.80% | 532.43% | 382.1 MiB |
| REST c50 | 4 | 714.73% | 850.95% | 597.5 MiB |
| WS ws20 | 4 | 2.74% | 4.79% | 590.2 MiB |

内存随 worker 数近似线性增长（每 worker 约 140–150 MiB）。

## 4. 复现命令

```powershell
# 前置：docker compose up -d 且已执行 data-init（数据索引齐全）
python perf/run_all.py --workers 1   # 基线（单进程）
python perf/run_all.py --workers 4   # 默认部署（4 worker）
python perf/run_all.py --keep        # 保留 perf-backend 容器便于排查
```

原始结果（JSON + stats 采样 + 自动汇总）：

- 单 worker：`perf/results/20261209T222902_w1/`
- 四 worker：`perf/results/20261209T223601_w4/`
- 定位瓶颈时的对照实验：`perf/results/diag/`

## 5. 瓶颈分析（有实测依据）

1. **单进程 GIL 串行化是首要瓶颈**。
   单 worker 下 `/health` 在 50 并发仍可达 1104 req/s，而 SQLite 接口在 10 并发即塌缩到 3.3 req/s；
   在容器内直接对 `MarketDataRepository.list_assets()` 做 10 线程压测仅 66 req/s，
   但同一查询单线程可达 18,600 次/秒（0.05 ms）。
   说明不是 SQL 慢，而是 **每请求新建连接 + Python 行物化在单进程内被 GIL 串行化**。
   4 worker 后同接口 10 并发从 65 → 967 req/s（对照实验 `diag/w4_c10_assets.json`）。
2. **每次请求全量物化数据**：`FuturesTurnoverService.list_turnover()` 无日期条件时读取全部 1,924 行再切片，
   单并发 19.8 ms，10 并发恶化到秒级；行情序列接口每次返回全历史点。
3. **WebSocket 行情缓存曾按需懒加载且 TTL 仅 30 秒**：39 个资产全量序列加载约 13 秒，
   缓存过期后首个订阅者要承担整段加载（实测首帧 13.47 s）。
4. 限流为单进程内存实现，多 worker 后每桶独立，实际限流额度变为 `worker 数 × 配置值`（部署须知）。

## 6. 已落地的改进

| 改进 | 位置 | 实测效果 |
| --- | --- | --- |
| uvicorn 默认 4 worker（`UVICORN_WORKERS` 可调） | `backend/Dockerfile`、`docker-compose.yml`、`.env.example` | 10 并发吞吐 3.30 → 154.06 req/s；50 并发连接错误 69 → 0 |
| 行情缓存启动预热 + TTL 30s → 300s | `app/realtime.py`、`app/main.py`、`app/config.py` | WS 首帧快照 P95 13,472 ms → 2.12 ms（单客户端） |

## 7. 后续改进建议（尚未实施）

1. **热点接口加进程内缓存**：`/market/assets` 等元数据接口按 TTL 缓存，避免每请求查库。
2. **SQL 层分页**：期货/指标等接口把 `LIMIT/OFFSET` 下推到 SQLite，替代全量读取后内存切片。
3. **连接复用**：仓储层改为线程局部连接或连接池，消除每请求 `sqlite3.connect` 开销。
4. **高并发场景启用 WAL 与只读连接**，或将热点聚合查询迁移到已部署的 ClickHouse。
5. **前端 567 KiB 首屏资源**：可做路由级分包与 ECharts 按需引入，进一步压缩传输量。
6. 若需要严格的多用户限流，多 worker 下应改用 Redis 等共享计数器。

## 8. 未测量/限制说明

- 浏览器渲染指标（FCP/LCP/TTI）：**未测量**，本报告只给 HTTP 层数据。
- 未使用 JMeter/Gatling：本机无该工具链，改用可复现的 Python 脚本，脚本与原始数据均已提交。
- 50 并发以上未继续加压（100/200 并发）：当前 4 worker 在 50 并发已出现秒级排队，
  更高压力只会放大排队，待完成第 7 节优化后再扩展。
- 测试为开发机单机结果，受 Docker Desktop 虚拟化层影响，不等同于生产服务器表现。
