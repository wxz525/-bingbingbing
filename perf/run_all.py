#!/usr/bin/env python3
"""性能测试编排：启动独立被测容器 → 采集环境与数据量 → 依次压测 → 记录资源占用。

被测对象：bingbingbing-backend:local 镜像的独立容器（端口 18000），
关闭限流与认证以测量服务本身能力；与 `docker compose` 的 8080 前端实例共用数据卷与代码。

用法：
    python perf/run_all.py
    python perf/run_all.py --keep     # 保留 perf-backend 容器便于排查
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT.parent / "data"
PERF_DIR = ROOT / "perf"
NETWORK = "bingbingbing_app-net"
CONTAINER = "perf-backend"
IMAGE = "bingbingbing-backend:local"
BASE = "http://127.0.0.1:18000"
FRONTEND = "http://localhost:8080"
CACHE_VOLUME = "bingbingbing_backend_cache"

DOCKER_EXE = shutil.which("docker")
if DOCKER_EXE is None:
    for candidate in (
        r"C:\Program Files\Docker\Docker\resources\bin\docker.exe",
        r"C:\Program Files\Docker\Docker\docker.exe",
        "/usr/local/bin/docker",
        "/usr/bin/docker",
    ):
        if Path(candidate).exists():
            DOCKER_EXE = candidate
            break
DOCKER = DOCKER_EXE or "docker"


def run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **kwargs)


def docker(*args: str) -> subprocess.CompletedProcess:
    return run([DOCKER, *args])


def http_json(url: str, timeout: float = 30.0):
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def wait_health(url: str, seconds: float = 90.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{url}/health", timeout=3) as response:
                if response.status == 200:
                    return True
        except Exception:
            time.sleep(1.0)
    return False


def start_backend(workers: int) -> None:
    docker("rm", "-f", CONTAINER)
    env = [
        "RATE_LIMIT_ENABLED=false",
        "AUTH_ENABLED=false",
        f"UVICORN_WORKERS={workers}",
        "MYSQL_USER=root",
        "MYSQL_PASSWORD=change_me",
        "MYSQL_DATABASE=gy_meta",
        "DATA_DIR=/app/data",
        "NEWS_INDEX_DIR=/app/cache/news",
        "INDICATOR_DB_PATH=/app/cache/indicator.db",
        "CALENDAR_DB_PATH=/app/cache/calendar.db",
        "TWITTER_DB_PATH=/app/cache/twitter.db",
        "WECHAT_DB_PATH=/app/cache/wechat.db",
        "FUTURES_DB_PATH=/app/cache/futures.db",
        "MARKET_DB_PATH=/app/cache/market.db",
        "REPORTS_DB_PATH=/app/cache/reports.db",
    ]
    args = [
        "run", "-d", "--name", CONTAINER,
        "--network", NETWORK,
        "-p", "18000:8000",
    ]
    for item in env:
        args += ["-e", item]
    args += [
        "-v", f"{DATA_DIR}:/app/data:ro",
        "-v", f"{CACHE_VOLUME}:/app/cache",
        IMAGE,
    ]
    result = docker(*args)
    if result.returncode != 0:
        raise RuntimeError(f"启动 perf 容器失败：{result.stderr.strip()}")
    if not wait_health(BASE, 120):
        logs = docker("logs", "--tail", "40", CONTAINER).stdout
        raise RuntimeError(f"perf 容器未在 120 秒内健康，日志：\n{logs}")


def sampler(stop: threading.Event, output: Path) -> None:
    with output.open("w", encoding="utf-8") as handle:
        while not stop.is_set():
            result = docker("stats", "--no-stream", "--format", "{{.CPUPerc}}|{{.MemUsage}}|{{.MemPerc}}", CONTAINER)
            line = result.stdout.strip()
            if line:
                handle.write(json.dumps({"ts": time.strftime("%H:%M:%S"), "raw": line}, ensure_ascii=False) + "\n")
            time.sleep(0.5)


def parse_stats(path: Path) -> dict[str, float]:
    cpu: list[float] = []
    mem_mib: list[float] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        raw = json.loads(line)["raw"]
        parts = raw.split("|")
        if len(parts) != 3:
            continue
        try:
            cpu.append(float(parts[0].strip().rstrip("%")))
        except ValueError:
            pass
        match = re.match(r"([\d.]+)\s*([KMGT]?i?B)", parts[1].split("/")[0].strip())
        if match:
            value = float(match.group(1))
            unit = match.group(2)
            factor = {"B": 1 / 1048576, "KiB": 1 / 1024, "MiB": 1, "GiB": 1024, "KB": 1 / 1000, "MB": 1, "GB": 1000}.get(unit, 1)
            mem_mib.append(value * factor)
    if not cpu:
        return {"samples": 0}
    return {
        "samples": len(cpu),
        "cpu_avg_pct": round(sum(cpu) / len(cpu), 2),
        "cpu_max_pct": round(max(cpu), 2),
        "mem_avg_mib": round(sum(mem_mib) / len(mem_mib), 1) if mem_mib else 0.0,
        "mem_max_mib": round(max(mem_mib), 1) if mem_mib else 0.0,
    }


def bench(client_args: list[str], output: Path, stats_output: Path | None = None) -> bool:
    """在 app 网络内用同镜像起一次性客户端容器，避免宿主机端口转发干扰测量。"""
    container_cmd = [
        "run", "--rm", "--network", NETWORK,
        "-v", f"{PERF_DIR}:/perf:ro",
        "-v", f"{output.parent}:/results",
        IMAGE, "python", *client_args,
    ]
    stop = threading.Event()
    thread = None
    if stats_output is not None:
        thread = threading.Thread(target=sampler, args=(stop, stats_output), daemon=True)
        thread.start()
    result = run([DOCKER, *container_cmd])
    stop.set()
    if thread is not None:
        thread.join(timeout=5)
    if result.returncode != 0:
        print(f"  失败：{result.stderr.strip()[:400]}")
        return False
    print(f"  OK -> {output.name}")
    return True


def bench_host(command: list[str], output: Path) -> bool:
    result = run(command)
    if result.returncode != 0:
        print(f"  失败：{result.stderr.strip()[:400]}")
        return False
    print(f"  OK -> {output.name}")
    return True


def collect_environment(profile_path: Path) -> dict:
    info = docker("info", "--format", "{{json .}}")
    environment: dict = {}
    try:
        raw = json.loads(info.stdout)
        environment = {
            "docker_server": raw.get("ServerVersion"),
            "docker_ncpu": raw.get("NCPU"),
            "docker_mem_total_bytes": raw.get("MemTotal"),
            "docker_os": raw.get("OperatingSystem"),
            "docker_arch": raw.get("Architecture"),
            "docker_kernel": raw.get("KernelVersion"),
        }
    except Exception:
        environment = {"docker_info_error": info.stderr.strip()[:300]}
    environment["compose_version"] = docker("compose", "version", "--short").stdout.strip()
    inspect = docker("image", "inspect", IMAGE, "--format", "{{.Id}}|{{.Created}}|{{.Size}}")
    environment["backend_image"] = inspect.stdout.strip()
    environment["python"] = sys.version.split()[0]
    environment["measured_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")

    sources: dict[str, object] = {}
    for name, url in {
        "market_assets": f"{BASE}/api/v1/market/assets",
        "news_meta": f"{BASE}/api/v1/news/meta",
        "summaries": f"{BASE}/api/v1/summaries?page_size=1",
        "indicators": f"{BASE}/api/v1/economic-indicators?limit=1",
        "calendar": f"{BASE}/api/v1/economic-calendar/events?limit=1",
        "futures": f"{BASE}/api/v1/futures/turnover?limit=1",
        "twitter": f"{BASE}/api/v1/twitter/posts?limit=1",
        "wechat": f"{BASE}/api/v1/wechat/articles?limit=1",
        "admin_status": f"{BASE}/api/v1/admin/status",
    }.items():
        try:
            payload = http_json(url, 60)
            if name == "market_assets":
                sources[name] = {"assets": len(payload.get("items", []))}
            elif name == "news_meta":
                sources[name] = {key: payload.get(key) for key in ("total", "source_count", "indexed_rows")}
            elif name == "admin_status":
                sources[name] = {
                    "datasets": payload.get("datasets"),
                    "version": payload.get("version"),
                }
            else:
                sources[name] = {"total": payload.get("total")}
        except Exception as exc:
            sources[name] = {"error": repr(exc)[:160]}
    profile = {"environment": environment, "data_sources": sources}
    profile_path.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")
    return profile


def fmt(value) -> str:
    return f"{value:.2f}" if isinstance(value, float) else str(value)


def write_summary(results_dir: Path, profile: dict, rest: dict, ws: dict, page: dict, resources: dict) -> None:
    lines: list[str] = ["# 性能测试结果", ""]
    env = profile["environment"]
    lines += [
        f"- 测试时间：{env.get('measured_at')}",
        f"- 环境：Windows + Docker Desktop，{env.get('docker_ncpu')} vCPU / "
        f"{round((env.get('docker_mem_total_bytes') or 0) / 1024 ** 3, 1)} GiB（WSL2 虚拟机）",
        f"- 后端镜像：{env.get('backend_image')}",
        f"- uvicorn worker 数：{env.get('uvicorn_workers', 'n/a')}",
        f"- Compose：{env.get('compose_version')}，Python：{env.get('python')}",
        "",
        "## 数据量",
        "",
        "| 数据源 | 规模 |",
        "| --- | --- |",
    ]
    sources = profile["data_sources"]
    lines.append(f"| 行情资产 | {sources.get('market_assets', {}).get('assets', 'n/a')} 个资产 |")
    lines.append(f"| 新闻 | {sources.get('news_meta', {}).get('total', 'n/a')} 条 |")
    lines.append(f"| 研报摘要 | {sources.get('summaries', {}).get('total', 'n/a')} 条 |")
    lines.append(f"| 宏观指标 | {sources.get('indicators', {}).get('total', 'n/a')} 个 |")
    lines.append(f"| 日历事件 | {sources.get('calendar', {}).get('total', 'n/a')} 条 |")
    lines.append(f"| 期货成交额 | {sources.get('futures', {}).get('total', 'n/a')} 条 |")
    lines.append(f"| Twitter | {sources.get('twitter', {}).get('total', 'n/a')} 条 |")
    lines.append(f"| 公众号 | {sources.get('wechat', {}).get('total', 'n/a')} 条 |")
    datasets = sources.get("admin_status", {}).get("datasets") or []
    for item in datasets:
        lines.append(f"| SQLite `{item['name']}` | {round(item['size_bytes'] / 1024 ** 2, 1)} MiB |")
    lines += ["", "## REST API", "", "| 场景 | 请求数 | 吞吐(req/s) | avg(ms) | p95(ms) | p99(ms) | max(ms) | 错误 |", "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for name, payload in rest.items():
        latency = payload["latency_ms"]
        lines.append(
            f"| {name} | {latency['count']} | {payload['throughput_rps']} | {latency['avg']} | "
            f"{latency['p95']} | {latency['p99']} | {latency['max']} | {payload['connection_errors']} |"
        )
    lines += ["", "## WebSocket", "", "| 场景 | 客户端 | 首帧快照 p95(ms) | ping RTT p95(ms) | 间隔抖动 avg(ms) | 断线 |", "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for name, payload in ws.items():
        lines.append(
            f"| {name} | {payload['clients']} | {payload['first_snapshot_ms']['p95']} | "
            f"{payload['ping_rtt_ms']['p95']} | {payload['interval_deviation_ms']['mean_abs']} | {payload['disconnects']} |"
        )
    lines += ["", "## 前端页面（HTTP 层）", ""]
    if page:
        html = page["html"]
        lines.append(f"- 首页 HTML：avg {html['total_ms']['avg']} ms，p95 {html['total_ms']['p95']} ms，{html['bytes']} bytes")
        lines.append(f"- 首屏静态资源：{len(page['assets'])} 个，合计 {round(page['first_view_total_bytes'] / 1024, 1)} KiB")
        lines.append("- FCP/LCP 等浏览器渲染指标：**未测量**")
    else:
        lines.append("- 未执行（前端不可达或跳过）")
    lines += ["", "## 服务端资源占用（被测后端容器）", "", "| 场景 | CPU 平均 | CPU 峰值 | 内存峰值 |", "| --- | ---: | ---: | ---: |"]
    for name, payload in resources.items():
        if not payload or payload.get("samples", 0) == 0:
            lines.append(f"| {name} | n/a | n/a | n/a |")
            continue
        lines.append(
            f"| {name} | {payload['cpu_avg_pct']}% | {payload['cpu_max_pct']}% | {payload['mem_max_mib']} MiB |"
        )
    lines += [
        "",
        "## 复现命令",
        "",
        "```powershell",
        "python perf/run_all.py",
        "```",
        "",
        f"原始数据：`{results_dir.as_posix()}`",
    ]
    (results_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="性能测试编排")
    parser.add_argument("--keep", action="store_true", help="结束后保留 perf-backend 容器")
    parser.add_argument("--workers", type=int, default=4, help="被测后端 uvicorn worker 数")
    args = parser.parse_args()

    if not DATA_DIR.exists():
        print(f"数据目录不存在：{DATA_DIR}")
        return 1
    if docker("info").returncode != 0:
        print("Docker 不可用，请先启动 Docker Desktop")
        return 1

    timestamp = time.strftime("%Y%m%dT%H%M%S")
    results_dir = PERF_DIR / "results" / f"{timestamp}_w{args.workers}"
    results_dir.mkdir(parents=True, exist_ok=True)

    print(f"[1/6] 启动被测后端容器 {CONTAINER}（workers={args.workers}，关闭限流/认证）")
    try:
        start_backend(args.workers)
    except Exception as exc:
        print(exc)
        return 1

    try:
        print("[2/6] 采集环境与数据量")
        profile = collect_environment(results_dir / "env.json")
        profile["environment"]["uvicorn_workers"] = args.workers
        assets = http_json(f"{BASE}/api/v1/market/assets")["items"]
        series_name = assets[0]["name"] if assets else "沪深300"
        series_path = "/api/v1/market/series/" + urllib.parse.quote(series_name)
        ws_assets = [item["name"] for item in assets[:2]] or ["沪深300"]
        print(f"  资产数：{len(assets)}，序列接口样例：{series_name}")

        endpoints = [
            "/api/v1/market/assets",
            series_path,
            "/api/v1/news?page_size=20",
            "/api/v1/economic-indicators?limit=50",
            "/api/v1/summaries?page_size=20",
        ]

        rest: dict[str, dict] = {}
        resources: dict[str, dict] = {}
        print("[3/6] REST 压测（客户端容器位于同一 Docker 网络）")
        for label, concurrency, duration in (("c1", 1, 20), ("c10", 10, 30), ("c50", 50, 30)):
            output = results_dir / f"rest_{label}.json"
            stats = results_dir / f"stats_rest_{label}.jsonl"
            command = [
                "/perf/rest_bench.py",
                "--base-url", "http://perf-backend:8000",
                "--concurrency", str(concurrency),
                "--duration", str(duration),
                "--output", f"/results/{output.name}",
            ]
            for endpoint in endpoints:
                command += ["--endpoint", endpoint]
            print(f"  - {label}（{concurrency} 并发，{duration}s）")
            if bench(command, output, stats):
                rest[label] = json.loads(output.read_text(encoding="utf-8"))
                resources[f"REST {label}"] = parse_stats(stats)

        print("[4/6] WebSocket 压测")
        websockets: dict[str, dict] = {}
        for label, clients, duration in (("ws1", 1, 20), ("ws20", 20, 20)):
            output = results_dir / f"{label}.json"
            stats = results_dir / f"stats_{label}.jsonl"
            command = [
                "/perf/ws_bench.py",
                "--url", "ws://perf-backend:8000/api/v1/ws/market",
                "--clients", str(clients),
                "--interval", "5",
                "--duration", str(duration),
                "--output", f"/results/{output.name}",
            ]
            for name in ws_assets:
                command += ["--asset", name]
            print(f"  - {label}（{clients} 客户端，{duration}s）")
            if bench(command, output, stats):
                websockets[label] = json.loads(output.read_text(encoding="utf-8"))
                resources[f"WS {label}"] = parse_stats(stats)

        print("[5/6] 前端页面加载（HTTP 层，宿主机 -> nginx）")
        page_output = results_dir / "page_load.json"
        page: dict | None = None
        page_command = [
            sys.executable, str(PERF_DIR / "page_load.py"),
            "--base-url", FRONTEND, "--iterations", "10", "--output", str(page_output),
        ]
        if bench_host(page_command, page_output):
            page = json.loads(page_output.read_text(encoding="utf-8"))

        print("[6/6] 生成汇总")
        write_summary(results_dir, profile, rest, websockets, page or {}, resources)
        print(f"结果目录：{results_dir}")
        summary = (results_dir / "summary.md").read_text(encoding="utf-8")
        print(summary)
        return 0
    finally:
        if not args.keep:
            docker("rm", "-f", CONTAINER)


if __name__ == "__main__":
    raise SystemExit(main())
