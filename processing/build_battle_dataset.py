"""Build the `matches` table (docs/DATA_CONTRACT.md) from the raw Kaggle episodes.

One row per episode. Files are parsed in parallel (one process per core).

    python -m processing.build_battle_dataset                  # auto-detect raw dir
    python -m processing.build_battle_dataset --raw-dir PATH --workers 8 --limit 500

Raw directory, in order: --raw-dir, $POKE_RAW_DIR, data/raw (if it holds JSON),
then the kagglehub cache (so the 21 GB dataset does not have to be copied).
Output: data/processed/matches.parquet + data/analytics/ingestion_stats.json
"""
from __future__ import annotations

import argparse
import json
import os
import time
from multiprocessing import Pool
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUT = PROJECT_ROOT / "data" / "processed" / "matches.parquet"
STATS = PROJECT_ROOT / "data" / "analytics" / "ingestion_stats.json"
DATASET = "pokemon-tcg-ai-battle-episodes-2026-07-15"
KAGGLE_CACHE = Path.home() / ".cache" / "kagglehub" / "datasets" / "kaggle" / DATASET / "versions"


def find_raw_dir(arg: str | None) -> Path:
    for cand in (arg, os.environ.get("POKE_RAW_DIR")):
        if cand:
            return Path(cand)
    local = PROJECT_ROOT / "data" / "raw"
    if local.exists() and any(local.glob("*.json")):
        return local
    if KAGGLE_CACHE.exists():
        versions = sorted(KAGGLE_CACHE.iterdir(), key=lambda p: p.name)
        if versions:
            return versions[-1]
    raise FileNotFoundError("Aucun dossier d'épisodes : lance ingestion/download_data.py ou --raw-dir")


def parse_episode(path: str) -> dict | None:
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        steps = d.get("steps") or []
        rewards = d.get("rewards") or [None, None]
        statuses = d.get("statuses") or [None, None]
        info = d.get("info") or {}
        names = info.get("TeamNames") or [a.get("Name") for a in info.get("Agents", [])] or ["?", "?"]
        deck_0 = deck_1 = []
        if len(steps) > 1 and len(steps[1]) == 2:
            deck_0 = [int(x) for x in (steps[1][0].get("action") or []) if isinstance(x, int)]
            deck_1 = [int(x) for x in (steps[1][1].get("action") or []) if isinstance(x, int)]
        first_player, n_turns = None, None
        for step in reversed(steps):  # last state holds final turn + first player
            for agent in step:
                cur = (agent.get("observation") or {}).get("current")
                if cur:
                    n_turns = max(n_turns or 0, int(cur.get("turn") or 0))
                    fp = cur.get("firstPlayer")
                    if fp in (0, 1):
                        first_player = fp
            if n_turns is not None and first_player is not None:
                break
        return {
            "episode_id": int(info.get("EpisodeId") or d.get("id") or Path(path).stem),
            "player_0": str(names[0]), "player_1": str(names[1]),
            "reward_0": rewards[0], "reward_1": rewards[1],
            "deck_0": deck_0, "deck_1": deck_1,
            "n_steps": len(steps), "n_turns": n_turns, "first_player": first_player,
            "status_0": statuses[0], "status_1": statuses[1],
            "source_date": "2026-07-15",
            "file_bytes": os.path.getsize(path),
        }
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        return None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir")
    ap.add_argument("--workers", type=int, default=os.cpu_count())
    ap.add_argument("--limit", type=int)
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args(argv)

    raw = find_raw_dir(a.raw_dir)
    files = sorted(str(p) for p in raw.glob("*.json"))[: a.limit]
    print(f"[ingest] {len(files)} épisodes dans {raw} — {a.workers} workers")
    t0 = time.perf_counter()
    with Pool(a.workers) as pool:
        rows = [r for r in pool.imap_unordered(parse_episode, files, chunksize=8) if r]
    dt = time.perf_counter() - t0

    df = pd.DataFrame(rows).sort_values("episode_id")
    for c in ("reward_0", "reward_1", "n_turns", "first_player"):
        df[c] = pd.to_numeric(df[c], errors="coerce").astype("Int64")
    total_bytes = int(df.pop("file_bytes").sum())
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out, index=False)

    stats = {"files": len(files), "parsed": len(df), "failed": len(files) - len(df),
             "workers": a.workers, "seconds": round(dt, 2), "raw_gb": round(total_bytes / 1e9, 3),
             "episodes_per_s": round(len(df) / dt, 1), "mb_per_s": round(total_bytes / 1e6 / dt, 1),
             "parquet_mb": round(out.stat().st_size / 1e6, 2)}
    STATS.parent.mkdir(parents=True, exist_ok=True)
    STATS.write_text(json.dumps(stats, indent=2))
    print(f"[ingest] {stats}")
    print(f"[save]   {out}")


if __name__ == "__main__":
    main()
