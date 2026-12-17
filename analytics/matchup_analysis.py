"""Matchup analysis: deck type vs deck type, archetype vs archetype, and
ad-hoc queries such as "win-rate when I play card X against a Water deck".

    python -m analytics.matchup_analysis
    python -m analytics.matchup_analysis --card "Dragapult ex" --opp-type Water
    python -m analytics.matchup_analysis --card "Dragapult ex" --max-turns 5
"""
from __future__ import annotations

import argparse

import numpy as np
import pandas as pd

from analytics.common import (MIN_GAMES, load_card_names, load_matches,
                              save_fig, save_json, setup_plot, to_player_long,
                              wilson_ci, DIVERGING, TEXT, TEXT_2)


def matchup_table(long: pd.DataFrame, a: str, b: str, min_games: int = MIN_GAMES) -> pd.DataFrame:
    """Win-rate of `a` against `b` (mirror matches excluded)."""
    d = long[(long[a] != long[b]) & (long.draw == 0)]
    g = d.groupby([a, b]).agg(games=("won", "size"), wins=("won", "sum")).reset_index()
    g = g[g.games >= min_games].copy()
    g["win_rate"] = g.wins / g.games
    ci = [wilson_ci(w, n) for w, n in zip(g.wins, g.games)]
    g["ci_low"] = [c[0] for c in ci]
    g["ci_high"] = [c[1] for c in ci]
    return g.sort_values("games", ascending=False).reset_index(drop=True)


def plot_heatmap(table: pd.DataFrame, a: str, b: str, title: str, fname: str, top: int = 10):
    if table.empty:
        return
    from matplotlib.colors import LinearSegmentedColormap
    plt = setup_plot()
    popular = (table.groupby(a).games.sum() + table.groupby(b).games.sum()).nlargest(top).index
    t = table[table[a].isin(popular) & table[b].isin(popular)]
    wr = t.pivot(index=a, columns=b, values="win_rate").reindex(index=popular, columns=popular)
    n = t.pivot(index=a, columns=b, values="games").reindex(index=popular, columns=popular)
    cmap = LinearSegmentedColormap.from_list("div", DIVERGING)
    cmap.set_bad("#f6f5f2")
    fig, ax = plt.subplots(figsize=(1 + 0.75 * len(popular), 0.8 + 0.6 * len(popular)))
    im = ax.imshow(wr.to_numpy(dtype=float), cmap=cmap, vmin=0.2, vmax=0.8)
    ax.set_xticks(range(len(popular)), [str(c) for c in popular], rotation=45, ha="right")
    ax.set_yticks(range(len(popular)), [str(c) for c in popular])
    ax.grid(False)
    for i in range(len(popular)):
        for j in range(len(popular)):
            v, g = wr.iat[i, j], n.iat[i, j]
            if pd.notna(v):
                ax.text(j, i, f"{v:.0%}\n{int(g)}", ha="center", va="center", fontsize=7, color=TEXT)
    ax.set_xlabel("Adversaire")
    ax.set_ylabel("Deck joué")
    ax.set_title(title)
    cb = fig.colorbar(im, ax=ax, shrink=0.8)
    cb.ax.yaxis.set_major_formatter(lambda v, _: f"{v:.0%}")
    cb.set_label("Win-rate (ligne vs colonne)", color=TEXT_2)
    save_fig(fig, fname)


def resolve_card(card: str | int, names: dict[int, str]) -> set[int]:
    """Card name (case-insensitive) or id -> set of ids (same name = several prints)."""
    if isinstance(card, int) or str(card).isdigit():
        return {int(card)}
    ids = {i for i, n in names.items() if n.lower() == str(card).lower()}
    if not ids:
        ids = {i for i, n in names.items() if str(card).lower() in n.lower()}
    if not ids:
        raise ValueError(f"Carte inconnue : {card}")
    return ids


def query(long: pd.DataFrame, names: dict[int, str], card=None, opp_type=None,
          opp_card=None, deck_type=None, max_turns=None) -> dict:
    """Win-rate of the player under arbitrary conditions (used by the API too)."""
    d = long[long.draw == 0]
    desc = []
    if card is not None:
        ids = resolve_card(card, names)
        d = d[d.deck.map(lambda x: bool(ids & set(x)))]
        desc.append(f"joue {card}")
    if deck_type:
        d = d[d.deck_type.str.lower() == deck_type.lower()]
        desc.append(f"deck {deck_type}")
    if opp_type:
        d = d[d.opp_deck_type.str.lower() == opp_type.lower()]
        desc.append(f"contre deck {opp_type}")
    if opp_card is not None:
        ids = resolve_card(opp_card, names)
        d = d[d.opp_deck.map(lambda x: bool(ids & set(x)))]
        desc.append(f"contre {opp_card}")
    if max_turns is not None:
        d = d[d.n_turns < max_turns]
        desc.append(f"en moins de {max_turns} tours")
    games, wins = len(d), int(d.won.sum())
    lo, hi = wilson_ci(wins, games)
    return {"condition": ", ".join(desc) or "tous", "games": games, "wins": wins,
            "win_rate": wins / games if games else None, "ci_low": lo, "ci_high": hi}


def run(matches: pd.DataFrame | None = None, long: pd.DataFrame | None = None) -> dict:
    names = load_card_names()
    matches = matches if matches is not None else load_matches()
    long = long if long is not None else to_player_long(matches, names)

    by_type = matchup_table(long, "deck_type", "opp_deck_type")
    by_arch = matchup_table(long, "archetype", "opp_archetype")
    save_json(by_type, "matchups_type.json")
    save_json(by_arch, "matchups_archetype.json")
    plot_heatmap(by_type, "deck_type", "opp_deck_type",
                 "Matchups par type de deck", "matchups_type.png")
    plot_heatmap(by_arch, "archetype", "opp_archetype",
                 "Matchups entre archétypes", "matchups_archetype.png")
    return {"type_pairs": len(by_type), "archetype_pairs": len(by_arch)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--card")
    ap.add_argument("--opp-card")
    ap.add_argument("--deck-type")
    ap.add_argument("--opp-type")
    ap.add_argument("--max-turns", type=int)
    a = ap.parse_args()
    if any([a.card, a.opp_card, a.deck_type, a.opp_type, a.max_turns]):
        names = load_card_names()
        long = to_player_long(load_matches(), names)
        r = query(long, names, a.card, a.opp_type, a.opp_card, a.deck_type, a.max_turns)
        print(r)
    else:
        run()
