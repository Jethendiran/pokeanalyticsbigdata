"""Minimal async HTTP load generator (closed loop, fixed concurrency).

    python -m benchmarks.load_test http://127.0.0.1:8090/health -c 10 -n 500
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
from collections import Counter

import httpx


def percentile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return float("nan")
    k = (len(sorted_vals) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


async def run(url: str, method: str = "GET", payload=None, concurrency: int = 10,
              requests: int = 200, timeout: float = 30.0, warmup: int = 5) -> dict:
    """Send `requests` requests with `concurrency` workers; return latency stats (ms)."""
    limits = httpx.Limits(max_connections=concurrency, max_keepalive_connections=concurrency)
    async with httpx.AsyncClient(timeout=timeout, limits=limits, trust_env=False,
                                 follow_redirects=True) as client:
        async def one():
            t = time.perf_counter()
            try:
                r = await client.request(method, url, json=payload)
                return (time.perf_counter() - t) * 1000, r.status_code, len(r.content)
            except httpx.HTTPError as e:
                return (time.perf_counter() - t) * 1000, type(e).__name__, 0

        for _ in range(warmup):  # open connections, wake the instance
            await one()

        queue = asyncio.Queue()
        for _ in range(requests):
            queue.put_nowait(None)
        results = []

        async def worker():
            while True:
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                results.append(await one())

        t0 = time.perf_counter()
        await asyncio.gather(*(worker() for _ in range(concurrency)))
        wall = time.perf_counter() - t0

    ok = sorted(lat for lat, code, _ in results if code == 200)
    codes = Counter(str(code) for _, code, _ in results)
    return {
        "url": url, "method": method, "concurrency": concurrency, "requests": len(results),
        "ok": len(ok), "error_rate": round(1 - len(ok) / max(len(results), 1), 4),
        "status_codes": dict(codes), "wall_s": round(wall, 3),
        "rps": round(len(results) / wall, 1) if wall else None,
        "mean_ms": round(statistics.fmean(ok), 2) if ok else None,
        "p50_ms": round(percentile(ok, .50), 2), "p90_ms": round(percentile(ok, .90), 2),
        "p95_ms": round(percentile(ok, .95), 2), "p99_ms": round(percentile(ok, .99), 2),
        "max_ms": round(ok[-1], 2) if ok else None,
        "bytes_per_response": round(statistics.fmean(b for *_, b in results), 0) if results else 0,
    }


async def first_request_ms(url: str, timeout: float = 120.0) -> dict:
    """Latency of a single fresh request (cold start if the service scaled to zero)."""
    async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
        t = time.perf_counter()
        r = await client.get(url)
        return {"url": url, "status": r.status_code, "ms": round((time.perf_counter() - t) * 1000, 1)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("-X", "--method", default="GET")
    ap.add_argument("-d", "--data", help="JSON body")
    ap.add_argument("-c", "--concurrency", type=int, default=10)
    ap.add_argument("-n", "--requests", type=int, default=200)
    a = ap.parse_args()
    payload = json.loads(a.data) if a.data else None
    print(json.dumps(asyncio.run(run(a.url, a.method, payload, a.concurrency, a.requests)), indent=2))


if __name__ == "__main__":
    main()
