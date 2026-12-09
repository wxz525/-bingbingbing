#!/usr/bin/env python3
"""REST API 压测（仅标准库，无需安装压测工具）。

用法示例：
    python perf/rest_bench.py --base-url http://127.0.0.1:18000 \
        --concurrency 10 --duration 30 \
        --endpoint /api/v1/market/assets \
        --endpoint "/api/v1/news?page_size=20" \
        --output perf/results/xxx/rest_c10.json

实现要点：每个线程复用一个 HTTP keep-alive 连接，轮询请求所有 endpoint，
记录每次请求耗时（毫秒），输出 avg/p50/p95/p99/max 与吞吐（成功请求/秒）。
"""
from __future__ import annotations

import argparse
import json
import math
import threading
import time
import urllib.parse
from http.client import HTTPConnection

_local = threading.local()


def _connection(host: str, port: int) -> HTTPConnection:
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = HTTPConnection(host, port, timeout=30)
        _local.conn = conn
    return conn


def _get(host: str, port: int, path: str, new_connection: bool = False) -> tuple[int, float, int]:
    conn = None if new_connection else _connection(host, port)
    started = time.perf_counter()
    try:
        if conn is None:
            conn = HTTPConnection(host, port, timeout=30)
        conn.request(
            "GET",
            path,
            headers={"Accept-Encoding": "gzip", "Connection": "close" if new_connection else "keep-alive"},
        )
        response = conn.getresponse()
        body = response.read()
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return response.status, elapsed_ms, len(body)
    except Exception:
        try:
            conn.close()
        except Exception:
            pass
        _local.conn = None
        raise
    finally:
        if new_connection and conn is not None:
            conn.close()


def _percentile(sorted_values: list[float], ratio: float) -> float:
    if not sorted_values:
        return 0.0
    index = max(0, math.ceil(ratio * len(sorted_values)) - 1)
    return sorted_values[index]


def _stats(values: list[float]) -> dict[str, float]:
    if not values:
        return {"count": 0, "avg": 0.0, "p50": 0.0, "p95": 0.0, "p99": 0.0, "max": 0.0}
    ordered = sorted(values)
    return {
        "count": len(ordered),
        "avg": round(sum(ordered) / len(ordered), 2),
        "p50": round(_percentile(ordered, 0.50), 2),
        "p95": round(_percentile(ordered, 0.95), 2),
        "p99": round(_percentile(ordered, 0.99), 2),
        "max": round(ordered[-1], 2),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="REST 压测（标准库）")
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--endpoint", action="append", required=True)
    parser.add_argument("--concurrency", type=int, default=10)
    parser.add_argument("--duration", type=float, default=30.0, help="正式计时时长（秒）")
    parser.add_argument("--warmup", type=float, default=5.0, help="预热时长（秒，不计入统计）")
    parser.add_argument("--output", required=True)
    parser.add_argument(
        "--new-connection",
        action="store_true",
        help="每个请求新建连接（Connection: close），用于区分连接复用与协议延迟",
    )
    args = parser.parse_args()

    parsed = urllib.parse.urlsplit(args.base_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 80

    # 预热：每个 endpoint 各发一次，避免首请求建连与索引懒加载污染结果。
    for path in args.endpoint:
        try:
            _get(host, port, path, args.new_connection)
        except Exception:
            pass

    latencies: dict[int, list[float]] = {}
    codes: dict[int, dict[int, int]] = {}
    errors: list[str] = []

    def worker(index: int) -> None:
        local_lat: list[float] = []
        local_codes: dict[int, int] = {}
        cursor = index
        while time.monotonic() < deadline:
            path = args.endpoint[cursor % len(args.endpoint)]
            cursor += 1
            try:
                status, elapsed_ms, _ = _get(host, port, path, args.new_connection)
                local_codes[status] = local_codes.get(status, 0) + 1
                local_lat.append(elapsed_ms)
            except Exception as exc:  # 连接异常单独统计，不混入延迟
                errors.append(repr(exc)[:160])
                time.sleep(0.01)
        latencies[index] = local_lat
        codes[index] = local_codes

    started_wall = time.time()
    started = time.monotonic()
    deadline = started + args.warmup + args.duration
    threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(args.concurrency)]
    for thread in threads:
        thread.start()
    warmup_end = started + args.warmup
    while time.monotonic() < warmup_end:
        time.sleep(0.05)
    measured_start = time.monotonic()
    for thread in threads:
        thread.join()
    measured_elapsed = max(0.001, time.monotonic() - measured_start)

    merged = [value for values in latencies.values() for value in values]
    merged_codes: dict[str, int] = {}
    for local_codes in codes.values():
        for status, count in local_codes.items():
            merged_codes[str(status)] = merged_codes.get(str(status), 0) + count

    result = {
        "scenario": "rest",
        "base_url": args.base_url,
        "endpoints": args.endpoint,
        "concurrency": args.concurrency,
        "duration_seconds": args.duration,
        "warmup_seconds": args.warmup,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(started_wall)),
        "latency_ms": _stats(merged),
        "throughput_rps": round(len(merged) / measured_elapsed, 2),
        "status_codes": merged_codes,
        "connection_errors": len(errors),
        "sample_errors": errors[:5],
    }
    with open(args.output, "w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
