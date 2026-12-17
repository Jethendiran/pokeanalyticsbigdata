"""Win-rate analysis: global, first-player advantage, players, deck types,
archetypes and game length.

    python -m analytics.win_rate
Outputs -> data/analytics/*.json  and  reports/figures/*.png
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from analytics.common import (load_card_names, load_matches, rate_table,
                              save_fig, save_json, setup_plot, to_player_long,
                              wilson_ci, SERIES, TEXT_2)

QUICK_WIN_TURNS = 5


def summary(matches: pd.DataFrame, long: pd.DataFrame) -> dict:
    n = len(matches)
    decided = matches[matches.winner >= 0]
    out = {
        "matches": n,
        "players": int(pd.concat([matches.player_0, matches.player_1]).nunique()),
        "draw_rate": float((matches.winner == -1).mean()) if n else None,
        "seat0_win_rate": float((decided.winner == 0).mean()) if len(decided) else None,
    }
    fp = long.dropna(subset=["is_first"])
    fp = fp[fp.is_first == 1]
    if len(fp):
        lo, hi = wilson_ci(fp.won.sum(), len(fp))
        out["first_player_win_rate"] = float(fp.won.mean())
        out["first_player_ci"] = [lo, hi]
    turns = matches.n_turns.dropna()
    if len(turns):
        out["turns_mean"] = float(turns.mean())
        out["turns_median"] = float(turns.median())
        quick = matches[matches.n_turns < QUICK_WIN_TURNS]
        out["quick_win_threshold"] = QUICK_WIN_TURNS
        out["quick_games"] = int(len(quick))
        out["quick_games_share"] = float(len(quick) / len(turns))
    return out


def game_length(matches: pd.DataFrame, long: pd.DataFrame) -> pd.DataFrame:
    df = long.dropna(subset=["n_turns"]).copy()
    if df.empty:
        return pd.DataFrame()
    bins = [0, 4, 6, 8, 10, 13, 16, 20, np.inf]
    labels = ["<5", "5-6", "7-8", "9-10", "11-13", "14-16", "17-20", "21+"]
    df["turn_bucket"] = pd.cut(df.n_turns, bins=bins, labels=labels, right=True)
    # Win-rate of the first player by game length: does tempo matter in short games?
    fp = df.dropna(subset=["is_first"])
    fp = fp[fp.is_first == 1]
    res = rate_table(fp, "turn_bucket", min_games=1)
    res["turn_bucket"] = res["turn_bucket"].astype(str)
    res = res.set_index("turn_bucket").reindex(labels).dropna(subset=["games"]).reset_index()
    return res.rename(columns={"win_rate": "first_player_win_rate"})


def plot_players(players: pd.DataFrame, top: int = 15):
    plt = setup_plot()
    d = players.nlargest(top, "games").sort_values("win_rate")
    fig, ax = plt.subplots(figsize=(7, 0.35 * len(d) + 1.2))
    err = [d.win_rate - d.ci_low, d.ci_high - d.win_rate]
    ax.barh(d.player, d.win_rate, color=SERIES[0], height=0.6)
    ax.errorbar(d.win_rate, d.player, xerr=err, fmt="none", ecolor=TEXT_2, lw=1, capsize=2)
    ax.axvline(0.5, color=TEXT_2, lw=1, ls="--")
    ax.set_xlim(0, 1)
    ax.xaxis.set_major_formatter(lambda v, _: f"{v:.0%}")
    ax.set_xlabel("Win-rate (IC 95 %)")
    ax.set_title(f"Win-rate des {len(d)} joueurs les plus actifs")
    ax.grid(axis="y", visible=False)
    save_fig(fig, "win_rate_players.png")


def plot_groups(df: pd.DataFrame, col: str, title: str, fname: str, top: int = 12):
    if df.empty:
        return
    plt = setup_plot()
    d = df.nlargest(top, "games").sort_values("win_rate")
    fig, ax = plt.subplots(figsize=(7, 0.4 * len(d) + 1.2))
    ax.barh(d[col].astype(str), d.win_rate, color=SERIES[0], height=0.6)
    ax.errorbar(d.win_rate, d[col].astype(str), xerr=[d.win_rate - d.ci_low, d.ci_high - d.win_rate],
                fmt="none", ecolor=TEXT_2, lw=1, capsize=2)
    for y, (wr, g) in enumerate(zip(d.win_rate, d.games)):
        ax.text(1.0, y, f"{g} parties", va="center", ha="right", fontsize=8, color=TEXT_2)
    ax.axvline(0.5, color=TEXT_2, lw=1, ls="--")
    ax.set_xlim(0, 1)
    ax.xaxis.set_major_formatter(lambda v, _: f"{v:.0%}")
    ax.set_title(title)
    ax.grid(axis="y", visible=False)
    save_fig(fig, fname)


def plot_length(matches: pd.DataFrame):
    turns = matches.n_turns.dropna()
    if turns.empty:
        return
    plt = setup_plot()
    fig, ax = plt.subplots(figsize=(7, 3.5))
    ax.hist(turns, bins=range(int(turns.min()), int(turns.max()) + 2),
            color=SERIES[0], edgecolor="#fcfcfb", linewidth=1)
    ax.axvline(QUICK_WIN_TURNS, color=SERIES[1], lw=2)
    ax.text(0.98, 0.95,
            f"Parties finies en < {QUICK_WIN_TURNS} tours : {(turns < QUICK_WIN_TURNS).mean():.1%}",
            transform=ax.transAxes, ha="right", va="top", color=TEXT_2, fontsize=9)
    ax.set_xlabel("Nombre de tours")
    ax.set_ylabel("Parties")
    ax.set_title("Durée des parties")
    ax.grid(axis="x", visible=False)
    save_fig(fig, "game_length.png")


def run(matches: pd.DataFrame | None = None, long: pd.DataFrame | None = None) -> dict:
    matches = matches if matches is not None else load_matches()
    long = long if long is not None else to_player_long(matches, load_card_names())

    s = summary(matches, long)
    players = rate_table(long, "player")
    types = rate_table(long, "deck_type")
    archetypes = rate_table(long, "archetype")
    length = game_length(matches, long)

    save_json(s, "win_rate_summary.json")
    save_json(players, "player_stats.json")
    save_json(types, "deck_type_stats.json")
    save_json(archetypes, "archetype_stats.json")
    save_json(length, "game_length.json")

    if len(players):
        plot_players(players)
    plot_groups(types, "deck_type", "Win-rate par type de deck (énergie dominante)", "win_rate_deck_type.png")
    plot_groups(archetypes, "archetype", "Win-rate par archétype (attaquant principal)", "win_rate_archetype.png")
    plot_length(matches)

    print("\n=== Résumé ===")
    for k, v in s.items():
        print(f"  {k:24s} {v}")
    return s


if __name__ == "__main__":
    run()
