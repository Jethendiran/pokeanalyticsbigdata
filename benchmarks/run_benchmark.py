"""PokéAnalytics benchmark — ingestion, analytics pipeline, ML and HTTP services.

    python -m benchmarks.run_benchmark                          # every local section
    python -m benchmarks.run_benchmark --section http --ml-url http://127.0.0.1:8090
    python -m benchmarks.run_benchmark --section http --deployed  # Cloud Run (deploy/urls.json)
    python -m benchmarks.make_report                            # -> docs/BENCHMARK.md

Results are merged into benchmarks/results/results.json (one key per section/target),
so sections can be re-run independently.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import time
from datetime import datetime, timezone
from multiprocessing import Pool
from pathlib import Path

import numpy as np

from benchmarks.load_test import first_request_ms, run as load_run

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "benchmarks" / "results" / "results.json"
CONCURRENCY = (1, 10, 50)


def load_results() -> dict:
    return json.loads(RESULTS.read_text(encoding="utf-8")) if RESULTS.exists() else {}


def save_results(key: str, value) -> None:
    res = load_results()
    res[key] = value
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    RESULTS.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[bench] {key} -> {RESULTS.relative_to(ROOT)}")


def machine() -> dict:
    import psutil
    cpu = platform.processor()
    if os.name == "nt":
        import subprocess
        cpu = subprocess.run(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor).Name"],
                             capture_output=True, text=True).stdout.strip() or cpu
    return {"cpu": cpu, "logical_cores": os.cpu_count(),
            "physical_cores": psutil.cpu_count(logical=False),
            "ram_gb": round(psutil.virtual_memory().total / 2**30, 1),
            "os": platform.platform(), "python": platform.python_version(),
            "date": datetime.now(timezone.utc).isoformat(timespec="seconds")}


# --------------------------------------------------------------------------- #
# 1. Ingestion: raw JSON -> matches table, scaling with the number of processes
# --------------------------------------------------------------------------- #
def bench_ingestion(n_files: int, workers=(1, 2, 4, 8)) -> dict:
    from processing.build_battle_dataset import find_raw_dir, parse_episode
    files = sorted(str(p) for p in find_raw_dir(None).glob("*.json"))[:n_files]
    size = sum(os.path.getsize(f) for f in files)
    with Pool(4) as p:  # warm the OS file cache so every run reads from RAM
        list(p.imap_unordered(parse_episode, files, chunksize=8))
    rows = []
    for w in workers:
        t = time.perf_counter()
        if w == 1:
            ok = sum(parse_episode(f) is not None for f in files)
        else:
            with Pool(w) as p:
                ok = sum(r is not None for r in p.imap_unordered(parse_episode, files, chunksize=8))
        dt = time.perf_counter() - t
        rows.append({"workers": w, "seconds": round(dt, 2), "episodes_per_s": round(ok / dt, 1),
                     "mb_per_s": round(size / 1e6 / dt, 1)})
        print(f"[ingest] {w} workers: {dt:.1f}s")
    base = rows[0]["seconds"]
    for r in rows:
        r["speedup"] = round(base / r["seconds"], 2)
        r["efficiency"] = round(r["speedup"] / r["workers"], 2)
    full = ROOT / "data" / "analytics" / "ingestion_stats.json"
    return {"files": len(files), "sample_gb": round(size / 1e9, 3), "scaling": rows,
            "full_run": json.loads(full.read_text()) if full.exists() else None}


# --------------------------------------------------------------------------- #
# 2. Analytics pipeline: time of every stage on the full dataset
# --------------------------------------------------------------------------- #
def bench_pipeline() -> dict:
    import contextlib
    import io
    from analytics import deck_analysis, matchup_analysis, win_rate
    from analytics.common import load_card_names, load_matches, to_player_long
    from machine_learning import train_model

    stages, quiet = {}, contextlib.redirect_stdout(io.StringIO())

    def timed(name, fn):
        t = time.perf_counter()
        with quiet:
            out = fn()
        stages[name] = round(time.perf_counter() - t, 2)
        print(f"[pipeline] {name}: {stages[name]}s")
        return out

    matches = timed("load_parquet", load_matches)
    names = load_card_names()
    long = timed("player_long_table", lambda: to_player_long(matches, names))
    timed("win_rate", lambda: win_rate.run(matches, long))
    timed("deck_analysis_kmeans", lambda: deck_analysis.run(matches, long))
    timed("matchups", lambda: matchup_analysis.run(matches, long))
    timed("ml_train_cv_holdout", lambda: train_model.run(matches))
    return {"matches": len(matches), "player_rows": len(long), "stages_s": stages,
            "total_s": round(sum(stages.values()), 2)}


# --------------------------------------------------------------------------- #
# 3. ML: quality (from model_metrics.json) + in-process inference latency
# --------------------------------------------------------------------------- #
def bench_ml() -> dict:
    import joblib
    import pandas as pd
    from machine_learning.train_model import MODEL_DIR

    metrics = json.loads((ROOT / "data" / "analytics" / "model_metrics.json").read_text(encoding="utf-8"))
    decks = json.loads((ROOT / "data" / "analytics" / "sample_decks.json").read_text(encoding="utf-8"))
    t = time.perf_counter()
    b = joblib.load(MODEL_DIR / "winner_model.joblib")
    load_s = time.perf_counter() - t
    model, fb = b["model"], b["features"]
    if "n_jobs" in model.get_params():
        model.set_params(n_jobs=1)  # same setting as the ML API (see api/main.py)
    rng = np.random.default_rng(0)

    def rows(n):
        idx = rng.integers(0, len(decks), size=(n, 2))
        return pd.DataFrame([{"deck_0": decks[i]["deck"], "deck_1": decks[j]["deck"], "player_0": "?",
                              "player_1": "?", "first_player": 0} for i, j in idx])

    single = []
    for _ in range(200):
        df = rows(1)
        t = time.perf_counter()
        model.predict_proba(fb.transform(df))
        single.append((time.perf_counter() - t) * 1000)
    batch = []
    for n in (10, 100, 1000):
        df = rows(n)
        t = time.perf_counter()
        model.predict_proba(fb.transform(df))
        dt = time.perf_counter() - t
        batch.append({"batch": n, "ms": round(dt * 1000, 1), "predictions_per_s": round(n / dt)})
    s = np.sort(single)
    return {
        "best_model": metrics["best_model"], "n_train": metrics["n_train"], "n_test": metrics["n_test"],
        "cv": metrics["cv"], "holdout": metrics["holdout"], "timing": metrics.get("timing"),
        "model_load_s": round(load_s, 3),
        "single_prediction_ms": {"p50": round(float(np.percentile(s, 50)), 2),
                                 "p95": round(float(np.percentile(s, 95)), 2),
                                 "p99": round(float(np.percentile(s, 99)), 2)},
        "batch": batch,
    }


# --------------------------------------------------------------------------- #
# 4. HTTP: latency / throughput of every endpoint at several concurrency levels
# --------------------------------------------------------------------------- #
def endpoints(api_url: str | None, ml_url: str | None) -> list[tuple[str, str, str, dict | None]]:
    eps = []
    if api_url:
        for path in ("/", "/health", "/analytics", "/cards?limit=50", "/battles?limit=20"):
            eps.append(("api (Rust)", f"GET {path}", api_url + path, None))
    if ml_url:
        decks = json.loads((ROOT / "data" / "analytics" / "sample_decks.json").read_text(encoding="utf-8"))
        one = {"deck_0": decks[0]["deck"], "deck_1": decks[1]["deck"], "first_player": 0}
        batch = {"matches": [{"deck_0": decks[i % 20]["deck"], "deck_1": decks[(i + 1) % 20]["deck"]}
                             for i in range(100)]}
        eps += [("ml (Python)", "GET /health", ml_url + "/health", None),
                ("ml (Python)", "POST /predict", ml_url + "/predict", one),
                ("ml (Python)", "POST /predict/batch (100)", ml_url + "/predict/batch", batch)]
    return eps


def bench_http(api_url, ml_url, dash_url, requests_per_level: int, levels=CONCURRENCY) -> dict:
    out = {"api_url": api_url, "ml_url": ml_url, "dashboard_url": dash_url, "cold_start": [], "runs": []}
    for url in filter(None, [ml_url and ml_url + "/health", api_url and api_url + "/", dash_url]):
        try:
            out["cold_start"].append(asyncio.run(first_request_ms(url)))
        except Exception as e:  # noqa: BLE001
            out["cold_start"].append({"url": url, "error": repr(e)})
    for service, name, url, payload in endpoints(api_url, ml_url):
        for c in levels:
            n = max(requests_per_level, c * 5)
            if "batch" in name:
                n = max(n // 4, c * 2)
            r = asyncio.run(load_run(url, "POST" if payload else "GET", payload, c, n))
            r.update(service=service, endpoint=name)
            out["runs"].append(r)
            print(f"[http] {service:12s} {name:28s} c={c:<3d} rps={r['rps']:<7} p50={r['p50_ms']}ms "
                  f"p95={r['p95_ms']}ms err={r['error_rate']}")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--section", choices=["ingestion", "pipeline", "ml", "http", "all"], default="all")
    ap.add_argument("--deployed", action="store_true", help="benchmark the Cloud Run URLs in deploy/urls.json")
    ap.add_argument("--api-url")
    ap.add_argument("--ml-url", default="http://127.0.0.1:8090")
    ap.add_argument("--dashboard-url")
    ap.add_argument("--ingest-files", type=int, default=300)
    ap.add_argument("--requests", type=int, default=300)
    a = ap.parse_args(argv)

    save_results("machine", machine())
    if a.section in ("ingestion", "all"):
        save_results("ingestion", bench_ingestion(a.ingest_files))
    if a.section in ("pipeline", "all"):
        save_results("pipeline", bench_pipeline())
    if a.section in ("ml", "all"):
        save_results("ml", bench_ml())
    if a.section in ("http", "all"):
        if a.deployed:
            urls = json.loads((ROOT / "deploy" / "urls.json").read_text(encoding="utf-8-sig"))
            save_results("http_cloud_run", bench_http(urls["api"], urls["ml"], urls["dashboard"], a.requests))
        else:
            save_results("http_local", bench_http(a.api_url, a.ml_url, a.dashboard_url, a.requests))


if __name__ == "__main__":
    main()
