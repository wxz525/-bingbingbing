#!/usr/bin/env python3
"""前端页面加载时间（HTTP 传输层指标）。

说明：本脚本测量首页 HTML 与其引用的 JS/CSS 资源的
连接耗时、TTFB、总耗时与传输字节数，属于「网络 + 静态资源」层面的加载耗时；
不包含浏览器解析、布局、绘制与 LCP/FCP 等渲染指标（本机未安装浏览器性能工具，
渲染指标在报告中明确标注为未测量）。
"""
from __future__ import annotations

import argparse
import json
import math
import re
import time
import urllib.parse
from http.client import HTTPConnection

SCRIPT_RE = re.compile(r'<script[^>]+src="([^"]+)"')
STYLE_RE = re.compile(r'<link[^>]+href="([^"]+\.css)"')


def _percentile(sorted_values: list[float], ratio: float) -> float:
    if not sorted_values:
        return 0.0
    index = max(0, math.ceil(ratio * len(sorted_values)) - 1)
    return sorted_values[index]


def _summary(values: list[float]) -> dict[str, float]:
    if not values:
        return {"count": 0, "avg": 0.0, "p95": 0.0, "max": 0.0}
    ordered = sorted(values)
    return {
        "count": len(ordered),
        "avg": round(sum(ordered) / len(ordered), 2),
        "p95": round(_percentile(ordered, 0.95), 2),
        "max": round(ordered[-1], 2),
    }


def _fetch(host: str, port: int, path: str) -> dict[str, float]:
    conn = HTTPConnection(host, port, timeout=30)
    started = time.perf_counter()
    conn.connect()
    connected = time.perf_counter()
    conn.request("GET", path, headers={"Accept-Encoding": "gzip", "Connection": "close"})
    response = conn.getresponse()
    headers_at = time.perf_counter()
    body = response.read()
    finished = time.perf_counter()
    conn.close()
    return {
        "connect_ms": round((connected - started) * 1000.0, 2),
        "ttfb_ms": round((headers_at - started) * 1000.0, 2),
        "total_ms": round((finished - started) * 1000.0, 2),
        "bytes": len(body),
        "status": response.status,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="前端页面 HTTP 加载耗时")
    parser.add_argument("--base-url", default="http://localhost:8080")
    parser.add_argument("--iterations", type=int, default=10)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    parsed = urllib.parse.urlsplit(args.base_url)
    host = parsed.hostname or "localhost"
    port = parsed.port or 80

    html_runs = [_fetch(host, port, "/") for _ in range(args.iterations)]
    html_text = None
    # 重新取一次 HTML 用于解析资源列表
    conn = HTTPConnection(host, port, timeout=30)
    conn.request("GET", "/", headers={"Accept-Encoding": "gzip"})
    html_text = conn.getresponse().read().decode("utf-8", "ignore")
    conn.close()

    assets = sorted(set(SCRIPT_RE.findall(html_text)) | set(STYLE_RE.findall(html_text)))
    asset_results: dict[str, dict] = {}
    for asset in assets:
        runs = [_fetch(host, port, asset) for _ in range(args.iterations)]
        asset_results[asset] = {
            "connect_ms": _summary([run["connect_ms"] for run in runs]),
            "ttfb_ms": _summary([run["ttfb_ms"] for run in runs]),
            "total_ms": _summary([run["total_ms"] for run in runs]),
            "bytes": runs[0]["bytes"],
        }

    result = {
        "scenario": "page_load_http",
        "base_url": args.base_url,
        "iterations": args.iterations,
        "note": "仅 HTTP 传输层指标；FCP/LCP 等浏览器渲染指标未测量",
        "html": {
            "connect_ms": _summary([run["connect_ms"] for run in html_runs]),
            "ttfb_ms": _summary([run["ttfb_ms"] for run in html_runs]),
            "total_ms": _summary([run["total_ms"] for run in html_runs]),
            "bytes": html_runs[0]["bytes"],
        },
        "assets": asset_results,
        "first_view_total_bytes": html_runs[0]["bytes"] + sum(item["bytes"] for item in asset_results.values()),
    }
    with open(args.output, "w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
    print(json.dumps({"html_total_ms": result["html"]["total_ms"], "assets": len(asset_results)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
