"""Push analytics & ML results (data/analytics/*.json) to Firestore.

    python -m database.push_to_firestore --dry-run          # just count docs
    python -m database.push_to_firestore                    # results only
    python -m database.push_to_firestore --player-matches   # + 2 docs per match

Collections written
  summary/global        global KPIs (+ best model)
  player_stats          one doc per player
  card_stats            one doc per card
  deck_type_stats       one doc per deck type
  archetype_stats       one doc per archetype
  matchups              one doc per (deck, opponent) pair, kind = type | archetype
  deck_clusters         one doc per K-Means cluster
  model_metrics/latest  CV + hold-out metrics
  predictions           one doc per test match
  player_matches        (optional) 2 docs per match, used for native queries

Free tier = 20 000 writes/day: use --limit on player_matches while testing.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone

from analytics.common import ANALYTICS_DIR
from database.firestore_client import get_client, write_collection


def _load(name):
    p = ANALYTICS_DIR / name
    if not p.exists():
        print(f"[skip] {name} absent (lance d'abord analytics.run_all)")
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def player_match_docs(limit: int | None = None):
    from analytics.common import load_card_names, load_matches, to_player_long
    long = to_player_long(load_matches(), load_card_names())
    if limit:
        long = long.head(limit)
    for r in long.itertuples(index=False):
        yield {
            "episode_id": int(r.episode_id), "seat": int(r.seat),
            "player": r.player, "opponent": r.opponent,
            "won": bool(r.won), "draw": bool(r.draw),
            "is_first": None if r.is_first != r.is_first else bool(r.is_first),
            "n_turns": None if r.n_turns != r.n_turns else int(r.n_turns),
            "deck_type": r.deck_type, "opp_deck_type": r.opp_deck_type,
            "archetype": r.archetype, "opp_archetype": r.opp_archetype,
            "deck_cards": [int(c) for c in r.deck_cards],
            "opp_deck_cards": sorted({int(c) for c in r.opp_deck}),
        }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--player-matches", action="store_true")
    ap.add_argument("--limit", type=int, help="max player_matches docs")
    a = ap.parse_args(argv)

    db = None if a.dry_run else get_client()
    now = datetime.now(timezone.utc).isoformat()
    W = lambda *args, **kw: write_collection(db, *args, dry_run=a.dry_run, **kw)

    summary = _load("win_rate_summary.json")
    metrics = _load("model_metrics.json")
    if summary is not None:
        if metrics:
            summary["best_model"] = metrics["best_model"]
            summary["best_model_auc"] = metrics["holdout"][metrics["best_model"]]["roc_auc"]
        W("summary", [{**summary, "id": "global", "updated_at": now}], id_field="id")

    for fname, col, key in [
        ("player_stats.json", "player_stats", "player"),
        ("card_stats.json", "card_stats", "card_id"),
        ("deck_type_stats.json", "deck_type_stats", "deck_type"),
        ("archetype_stats.json", "archetype_stats", "archetype"),
        ("deck_clusters.json", "deck_clusters", "cluster"),
    ]:
        data = _load(fname)
        if data:
            W(col, data, id_field=key)

    for fname, kind, a_col, b_col in [
        ("matchups_type.json", "type", "deck_type", "opp_deck_type"),
        ("matchups_archetype.json", "archetype", "archetype", "opp_archetype"),
    ]:
        data = _load(fname)
        if data:
            docs = [{"kind": kind, "deck": d[a_col], "opponent": d[b_col],
                     **{k: d[k] for k in ("games", "wins", "win_rate", "ci_low", "ci_high")}}
                    for d in data]
            W("matchups", docs, id_func=lambda d: f"{d['kind']}__{d['deck']}__vs__{d['opponent']}")

    if metrics:
        W("model_metrics", [{**metrics, "id": "latest", "updated_at": now}], id_field="id")
    preds = _load("predictions.json")
    if preds:
        W("predictions", preds, id_field="episode_id")

    if a.player_matches:
        W("player_matches", player_match_docs(a.limit),
          id_func=lambda d: f"{d['episode_id']}_{d['seat']}")


if __name__ == "__main__":
    main()
