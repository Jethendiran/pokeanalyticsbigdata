"""Firestore vs MongoDB Atlas vs BigQuery on the same data and the same queries.

    python -m db_benchmark.run                                # all 3, load if needed
    python -m db_benchmark.run --backends mongodb --load      # force a reload
    python -m db_benchmark.run --reps 30 --concurrency 1,10,50

Meant to run as a Cloud Run Job in europe-west1 (next to the 3 databases), see
deploy/run_db_benchmark.ps1. Results: db_benchmark/results/latest.json and the
Firestore document bench_results/latest (read by the dashboard).
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from db_benchmark import dataset
from db_benchmark.backends import BACKENDS, make_backend

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "db_benchmark" / "results" / "latest.json"
SCAN_QUERIES = {"firestore": {"Q3", "Q6"}}  # client-side scans: 9 630 reads each


def load_dotenv(path=ROOT / ".env"):
    """KEY=VALUE lines -> os.environ (only keys not already set)."""
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def pct(vals, q):
    s = sorted(vals)
    k = (len(s) - 1) * q
    lo = int(k)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def stats(ms: list[float]) -> dict:
    return {"n": len(ms), "mean_ms": round(statistics.fmean(ms), 2), "p50_ms": round(pct(ms, .5), 2),
            "p95_ms": round(pct(ms, .95), 2), "min_ms": round(min(ms), 2), "max_ms": round(max(ms), 2)}


def call(b, q, data, i=0):
    p = data.params
    if q == "Q1":
        return b.q1(p["lookup_ids"][i % len(p["lookup_ids"])])
    return getattr(b, q.lower())(p)


def bench_backend(name, data, truth, a) -> dict:
    out = {"label": BACKENDS[name].label}
    t = time.perf_counter()
    b = make_backend(name)
    loaded = b.is_loaded(data)
    out["connect_ms"] = round((time.perf_counter() - t) * 1000, 1)
    if a.load or not loaded:
        print(f"[{name}] chargement de {len(data.matches) + len(data.player_matches)} documents…")
        out["load"] = b.load(data)
        print(f"[{name}] chargé en {out['load']['seconds']} s")
    else:
        out["load"] = {"skipped": True, "note": "déjà chargé (--load pour recharger)"}

    out["queries"] = {}
    for q in dataset.QUERIES:
        reps = a.scan_reps if q in SCAN_QUERIES.get(name, ()) else a.reps
        times, ans, cost = [], None, {}
        for i in range(reps + 1):  # +1: first call reported separately (cold)
            t = time.perf_counter()
            res = call(b, q, data, i)
            dt = (time.perf_counter() - t) * 1000
            if i == 0:
                ans, cold, cost = res, dt, dict(b.last_cost)
            else:
                times.append(dt)
        ok = dataset.same(ans, truth[q])
        out["queries"][q] = {**stats(times), "cold_ms": round(cold, 2), "correct": ok, "cost": cost}
        flag = "OK " if ok else "FAUX"
        print(f"[{name}] {q} {flag} p50={out['queries'][q]['p50_ms']:>8} ms  p95={out['queries'][q]['p95_ms']:>8} ms  {cost}")
        if not ok:
            out["queries"][q]["answer_sample"] = str(ans)[:300]

    out["concurrency"] = {}
    for q in ("Q1", "Q4"):
        out["concurrency"][q] = []
        for c in a.concurrency:
            n = max(a.conc_requests, c * 4)
            lat = []

            def one(i):
                t0 = time.perf_counter()
                call(b, q, data, i)
                return (time.perf_counter() - t0) * 1000

            t = time.perf_counter()
            errors = 0
            with ThreadPoolExecutor(max_workers=c) as ex:
                for fut in [ex.submit(one, i) for i in range(n)]:
                    try:
                        lat.append(fut.result())
                    except Exception:  # noqa: BLE001
                        errors += 1
            wall = time.perf_counter() - t
            r = {"concurrency": c, "requests": n, "errors": errors, "qps": round(len(lat) / wall, 1), **(stats(lat) if lat else {})}
            out["concurrency"][q].append(r)
            print(f"[{name}] charge {q} c={c:<3} {r['qps']:>7} req/s  p95={r.get('p95_ms')} ms  erreurs={errors}")
    try:
        out["storage"] = b.storage()
    except Exception as e:  # noqa: BLE001
        out["storage"] = {"error": repr(e)}
    return out


def store(res: dict):
    """Publish the results where the dashboard reads them (1 Firestore write)."""
    from google.cloud import firestore
    db = firestore.Client(project=os.environ.get("GCP_PROJECT", "pokeanalytics-bigdata"))
    doc = {"json": json.dumps(res, ensure_ascii=False), "created": res["meta"]["date"]}
    db.collection("bench_results").document("latest").set(doc)
    db.collection("bench_results").document(res["meta"]["date"].replace(":", "-")).set(doc)
    print("[store] Firestore bench_results/latest")


def main(argv=None):
    load_dotenv()
    ap = argparse.ArgumentParser()
    ap.add_argument("--backends", default="auto",
                    help="comma list, or auto = firestore,bigquery (+ mongodb if MONGODB_URI is set)")
    ap.add_argument("--load", action="store_true", help="force reload of the data")
    ap.add_argument("--reps", type=int, default=20)
    ap.add_argument("--scan-reps", type=int, default=3, help="reps for Firestore client-side scans (cost reads)")
    ap.add_argument("--concurrency", default="1,10,50")
    ap.add_argument("--conc-requests", type=int, default=100)
    ap.add_argument("--scale", type=int, default=1)
    ap.add_argument("--no-store", action="store_true")
    a = ap.parse_args(argv)
    a.concurrency = [int(x) for x in a.concurrency.split(",")]
    if a.backends == "auto":
        a.backends = "firestore,mongodb,bigquery" if os.environ.get("MONGODB_URI") else "firestore,bigquery"

    data = dataset.build(scale=a.scale)
    truth = dataset.ground_truth(data)
    res = {"meta": {
        "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "runner": "Cloud Run Job " + os.environ["CLOUD_RUN_JOB"] if os.environ.get("CLOUD_RUN_JOB") else f"local ({platform.node()})",
        "region": os.environ.get("BENCH_REGION", "local"),
        "rows": {"matches": len(data.matches), "player_matches": len(data.player_matches)},
        "scale": a.scale, "reps": a.reps, "scan_reps": a.scan_reps,
        "params": {k: v for k, v in data.params.items() if k != "lookup_ids"},
        "queries": {q: {"label": l, "stress": s} for q, (l, s) in dataset.QUERIES.items()},
    }, "backends": {}}
    for name in a.backends.split(","):
        try:
            res["backends"][name] = bench_backend(name, data, truth, a)
        except Exception as e:  # noqa: BLE001 - one failing DB must not kill the run
            print(f"[{name}] ÉCHEC : {e!r}")
            res["backends"][name] = {"label": BACKENDS[name].label, "error": repr(e)[:500]}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[save] {OUT.relative_to(ROOT)}")
    if not a.no_store:
        try:
            store(res)
        except Exception as e:  # noqa: BLE001
            print(f"[store] impossible : {e!r}")


if __name__ == "__main__":
    main()
