"""Data loaded into every database, the business queries, and their pandas ground truth.

Two tables / collections, identical in the three databases:
  bench_matches        one row per match       (4 815 rows)
  bench_player_matches one row per player-match (9 630 rows), with the list of
                       distinct cards of the deck (for "card X vs type Y" queries)
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from analytics.common import card_category, load_card_names, load_matches, to_player_long

MATCHES = "bench_matches"
PLAYER_MATCHES = "bench_player_matches"
QUICK_TURNS = 5
TOP_MIN_GAMES = 20

# id -> (label, what it stresses)
QUERIES = {
    "Q1": ("Lecture d'un match par id", "accès clé-valeur"),
    "Q2": ("Win-rate par type de deck", "GROUP BY 1 clé"),
    "Q3": ("Matrice archétype vs archétype", "GROUP BY 2 clés"),
    "Q4": ("Carte X contre type Y", "filtre tableau + égalité"),
    "Q5": (f"Parties finies en ≤ {QUICK_TURNS} tours", "filtre d'intervalle + agrégat"),
    "Q6": ("Top 10 joueurs (≥ 20 parties)", "GROUP BY + HAVING + tri"),
    "Q7": ("Durée moyenne des parties", "agrégat sur toute la table"),
}


@dataclass
class BenchData:
    matches: pd.DataFrame
    player_matches: pd.DataFrame
    params: dict = field(default_factory=dict)


def build(scale: int = 1, seed: int = 42) -> BenchData:
    """Flat tables from data/processed/matches.parquet. `scale` > 1 duplicates rows
    (new ids) to test larger volumes."""
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        m = load_matches()
        names = load_card_names()
        long = to_player_long(m, names)
    long = long[long.draw == 0]
    matches = pd.DataFrame({
        "episode_id": m.episode_id.astype("int64"),
        "player_0": m.player_0, "player_1": m.player_1,
        "winner": m.winner.astype("int64"),
        "n_turns": m.n_turns.astype("int64"), "n_steps": m.n_steps.astype("int64"),
    })
    pm = pd.DataFrame({
        "episode_id": long.episode_id.astype("int64"), "seat": long.seat.astype("int64"),
        "player": long.player, "opponent": long.opponent,
        "won": long.won.astype("int64"), "n_turns": long.n_turns.astype("int64"),
        "deck_type": long.deck_type, "opp_deck_type": long.opp_deck_type,
        "archetype": long.archetype, "opp_archetype": long.opp_archetype,
        "deck_cards": long.deck_cards.map(lambda c: [int(x) for x in c]),
    })
    # same deck types / archetypes on the match row, handy for point lookups
    seat0 = pm[pm.seat == 0].set_index("episode_id")
    matches["deck_type_0"] = matches.episode_id.map(seat0.deck_type)
    matches["deck_type_1"] = matches.episode_id.map(seat0.opp_deck_type)
    matches["archetype_0"] = matches.episode_id.map(seat0.archetype)
    matches["archetype_1"] = matches.episode_id.map(seat0.opp_archetype)
    matches = matches.dropna().reset_index(drop=True)

    if scale > 1:
        step = int(10 ** np.ceil(np.log10(matches.episode_id.max() + 1)))
        matches = pd.concat([matches.assign(episode_id=matches.episode_id + k * step) for k in range(scale)], ignore_index=True)
        pm = pd.concat([pm.assign(episode_id=pm.episode_id + k * step) for k in range(scale)], ignore_index=True)

    # query parameters: the most played (Pokémon card, opponent type) pair
    ex = pm[["deck_cards", "opp_deck_type"]].explode("deck_cards")
    ex = ex[ex.deck_cards.map(lambda c: card_category(int(c)) == "pokemon")]
    card, opp = ex.value_counts().index[0]
    rng = np.random.default_rng(seed)
    params = {"card": int(card), "card_name": names.get(int(card), str(card)), "opp_type": opp,
              "lookup_ids": [int(x) for x in rng.choice(matches.episode_id, size=200, replace=False)],
              "deck_types": sorted(pm.deck_type.unique().tolist()),
              "quick_turns": QUICK_TURNS, "top_min_games": TOP_MIN_GAMES}
    return BenchData(matches, pm, params)


# --------------------------------------------------------------------------- #
# Normalised answers (every backend must return exactly these shapes)
# --------------------------------------------------------------------------- #
def gw(df: pd.DataFrame, keys: list[str]) -> dict:
    g = df.groupby(keys).won.agg(["size", "sum"])
    return {"|".join(map(str, k if isinstance(k, tuple) else (k,))): [int(n), int(w)] for k, (n, w) in g.iterrows()}


def top_players(rows: list[tuple[str, int, int]], min_games: int) -> list[list]:
    """rows = (player, games, wins) -> top 10, deterministic tie-break."""
    rows = [r for r in rows if r[1] >= min_games]
    rows.sort(key=lambda r: (-r[2] / r[1], -r[1], r[0]))
    return [[p, int(g), int(w)] for p, g, w in rows[:10]]


def ground_truth(d: BenchData) -> dict:
    pm, p = d.player_matches, d.params
    first = d.matches.set_index("episode_id").loc[p["lookup_ids"][0]]
    sel = pm[pm.deck_cards.map(lambda c: p["card"] in c) & (pm.opp_deck_type == p["opp_type"])]
    quick = pm[pm.n_turns <= p["quick_turns"]]
    per_player = pm.groupby("player").won.agg(["size", "sum"])
    return {
        "Q1": [int(first.winner), int(first.n_turns)],
        "Q2": gw(pm, ["deck_type"]),
        "Q3": gw(pm, ["archetype", "opp_archetype"]),
        "Q4": [len(sel), int(sel.won.sum())],
        "Q5": [len(quick), int(quick.won.sum())],
        "Q6": top_players([(k, n, w) for k, (n, w) in per_player.iterrows()], p["top_min_games"]),
        "Q7": round(float(d.matches.n_turns.mean()), 6),
    }


def same(a, b) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        return a is not None and b is not None and abs(float(a) - float(b)) < 1e-6
    return a == b
