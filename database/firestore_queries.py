"""Business questions answered with native Firestore aggregation queries
on the `player_matches` collection (push it with --player-matches first).

    python -m database.firestore_queries quick-wins --max-turns 5
    python -m database.firestore_queries card-vs-type --card 121 --opp-type Water

Composite indexes: the first run of a filtered query may fail with a link
"create the index" -> open it, create the index, wait ~1 min, re-run.
"""
from __future__ import annotations

import argparse

from database.firestore_client import get_client


def _count(query) -> int:
    res = query.count(alias="n").get()
    return int(res[0][0].value)


def quick_wins(db, max_turns: int = 5) -> dict:
    """How many matches are won in fewer than `max_turns` turns?"""
    from google.cloud.firestore_v1.base_query import FieldFilter
    col = db.collection("player_matches")
    total = _count(col.where(filter=FieldFilter("won", "==", True)))
    quick = _count(col.where(filter=FieldFilter("won", "==", True))
                      .where(filter=FieldFilter("n_turns", "<", max_turns)))
    return {"matches_won": total, f"won_in_lt_{max_turns}_turns": quick,
            "share": quick / total if total else None}


def card_vs_type(db, card_id: int, opp_type: str) -> dict:
    """Win-rate when playing `card_id` against a deck of type `opp_type`."""
    from google.cloud.firestore_v1.base_query import FieldFilter
    q = (db.collection("player_matches")
         .where(filter=FieldFilter("deck_cards", "array_contains", card_id))
         .where(filter=FieldFilter("opp_deck_type", "==", opp_type)))
    games = _count(q)
    wins = _count(q.where(filter=FieldFilter("won", "==", True)))
    return {"card_id": card_id, "opp_type": opp_type, "games": games,
            "wins": wins, "win_rate": wins / games if games else None}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    q1 = sub.add_parser("quick-wins"); q1.add_argument("--max-turns", type=int, default=5)
    q2 = sub.add_parser("card-vs-type")
    q2.add_argument("--card", type=int, required=True)
    q2.add_argument("--opp-type", required=True)
    a = ap.parse_args()
    db = get_client()
    print(quick_wins(db, a.max_turns) if a.cmd == "quick-wins"
          else card_vs_type(db, a.card, a.opp_type))
