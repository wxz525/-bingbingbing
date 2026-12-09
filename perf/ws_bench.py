#!/usr/bin/env python3
"""WebSocket 推送压测：首帧快照延迟、推送间隔抖动、ping RTT、断线数。

依赖：websockets（后端镜像内置；宿主机可用 `python -m pip install websockets`）。
注意：服务端快照帧的 ts 为秒级字符串，无法作为高精度时间戳，因此：
  - 首帧延迟 = 发送 subscribe 到收到第一帧 snapshot 的客户端耗时；
  - 推送间隔抖动 = 连续 snapshot 到达间隔与订阅间隔之差的绝对值；
  - ping RTT = 发送 ping 到收到 pong 的往返耗时（含网络与调度）。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import statistics
import time

import websockets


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


async def _client(
    url: str,
    assets: list[str],
    interval: int,
    duration: float,
    index: int,
    collected: dict[int, dict[str, list[float]]],
    failures: list[str],
) -> None:
    first_snapshot_ms: list[float] = []
    rtts: list[float] = []
    arrivals: list[float] = []
    try:
        async with websockets.connect(url, open_timeout=15, close_timeout=5) as websocket:
            await websocket.recv()  # hello
            started = time.perf_counter()
            await websocket.send(json.dumps({"action": "subscribe", "assets": assets, "interval": interval}))
            deadline = time.monotonic() + duration
            next_ping = time.monotonic() + 1.0
            ping_sent = 0.0
            while time.monotonic() < deadline:
                timeout = max(0.05, min(next_ping, deadline) - time.monotonic())
                try:
                    raw = await asyncio.wait_for(websocket.recv(), timeout=timeout)
                except asyncio.TimeoutError:
                    raw = None
                if raw:
                    frame = json.loads(raw)
                    frame_type = frame.get("type")
                    if frame_type == "snapshot":
                        now = time.perf_counter()
                        if not first_snapshot_ms:
                            first_snapshot_ms.append((now - started) * 1000.0)
                        arrivals.append(time.monotonic())
                    elif frame_type == "pong" and ping_sent:
                        rtts.append((time.perf_counter() - ping_sent) * 1000.0)
                        ping_sent = 0.0
                if time.monotonic() >= next_ping:
                    ping_sent = time.perf_counter()
                    await websocket.send(json.dumps({"action": "ping"}))
                    next_ping += 1.0
    except Exception as exc:  # 记录断线/握手失败
        failures.append(f"client{index}: {exc!r}"[:160])

    expected_interval_ms = interval * 1000.0
    deviations = [
        abs((later - earlier) * 1000.0 - expected_interval_ms)
        for earlier, later in zip(arrivals, arrivals[1:])
    ]
    collected[index] = {
        "first_snapshot_ms": first_snapshot_ms,
        "rtt_ms": rtts,
        "interval_deviation_ms": deviations,
    }


async def _run(args: argparse.Namespace) -> dict:
    collected: dict[int, dict[str, list[float]]] = {}
    failures: list[str] = []
    started = time.time()
    await asyncio.gather(
        *(
            _client(args.url, args.asset, args.interval, args.duration, index, collected, failures)
            for index in range(args.clients)
        )
    )
    first = [value for item in collected.values() for value in item["first_snapshot_ms"]]
    rtts = [value for item in collected.values() for value in item["rtt_ms"]]
    deviations = [value for item in collected.values() for value in item["interval_deviation_ms"]]
    return {
        "scenario": "websocket",
        "url": args.url,
        "clients": args.clients,
        "assets_per_client": len(args.asset),
        "subscribe_interval_seconds": args.interval,
        "duration_seconds": args.duration,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(started)),
        "first_snapshot_ms": _stats(first),
        "ping_rtt_ms": _stats(rtts),
        "interval_deviation_ms": {
            **_stats(deviations),
            "mean_abs": round(statistics.fmean(deviations), 2) if deviations else 0.0,
        },
        "snapshot_frames": len(deviations) + len(collected),
        "disconnects": len(failures),
        "sample_failures": failures[:5],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="WebSocket 推送压测")
    parser.add_argument("--url", required=True, help="例如 ws://127.0.0.1:18000/api/v1/ws/market")
    parser.add_argument("--asset", action="append", required=True, help="订阅标的，可重复")
    parser.add_argument("--clients", type=int, default=1)
    parser.add_argument("--interval", type=int, default=5)
    parser.add_argument("--duration", type=float, default=20.0)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    result = asyncio.run(_run(args))
    with open(args.output, "w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
