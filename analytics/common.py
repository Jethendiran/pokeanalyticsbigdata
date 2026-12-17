"""Shared helpers for PokéAnalytics analytics & ML.

Reads the `matches` table defined in docs/DATA_CONTRACT.md, derives deck
features and exposes a "player-match" long table (2 rows per match) that every
analysis uses.
"""
from __future__ import annotations

import json
import math
import os
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROCESSED_DIR = PROJECT_ROOT / "data" / "processed"
ANALYTICS_DIR = PROJECT_ROOT / "data" / "analytics"
FIGURES_DIR = PROJECT_ROOT / "reports" / "figures"
CARD_REFERENCE = PROCESSED_DIR / "card_reference.csv"

# Minimum number of games before a rate is reported (avoids 1/1 = 100 %).
MIN_GAMES = int(os.environ.get("POKE_MIN_GAMES", 20))

ENERGY_TYPES = {
    1: "Grass", 2: "Fire", 3: "Water", 4: "Lightning",
    5: "Psychic", 6: "Fighting", 7: "Darkness", 8: "Metal",
    # typed special energies
    18: "Grass", 19: "Psychic", 20: "Fighting",
}


# --------------------------------------------------------------------------- #
# Card reference
# --------------------------------------------------------------------------- #
def card_category(card_id: int) -> str:
    if card_id <= 20:
        return "energy"
    if card_id < 1079:
        return "pokemon"
    return "trainer"


def load_card_names() -> dict[int, str]:
    if not CARD_REFERENCE.exists():
        return {}
    ref = pd.read_csv(CARD_REFERENCE, encoding="utf-8-sig")
    return dict(zip(ref["id"].astype(int), ref["name"].astype(str)))


# --------------------------------------------------------------------------- #
# Loading
# --------------------------------------------------------------------------- #
def default_matches_path() -> Path:
    env = os.environ.get("POKE_MATCHES")
    if env:
        return Path(env)
    for name in ("matches.parquet", "matches.jsonl"):
        p = PROCESSED_DIR / name
        if p.exists():
            return p
    return PROCESSED_DIR / "matches.parquet"


def load_matches(path: Path | str | None = None) -> pd.DataFrame:
    """Load and validate the matches table."""
    path = Path(path) if path else default_matches_path()
    if not path.exists():
        raise FileNotFoundError(
            f"{path} introuvable. Lance d'abord l'ingestion "
            "(processing/build_battle_dataset.py) ou fixe POKE_MATCHES."
        )
    if path.suffix == ".parquet":
        df = pd.read_parquet(path)
    else:
        df = pd.read_json(path, lines=True)

    required = ["episode_id", "player_0", "player_1", "reward_0", "reward_1",
                "deck_0", "deck_1", "n_steps"]
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise ValueError(f"Colonnes manquantes dans {path.name}: {missing}")

    for col in ("n_turns", "first_player"):
        if col not in df.columns:
            df[col] = np.nan

    df["deck_0"] = df["deck_0"].apply(lambda d: [int(x) for x in d])
    df["deck_1"] = df["deck_1"].apply(lambda d: [int(x) for x in d])

    n0 = len(df)
    df = df.drop_duplicates("episode_id")
    # keep only finished games with a valid decklist
    ok = df["deck_0"].map(len).gt(0) & df["deck_1"].map(len).gt(0)
    if "status_0" in df.columns:
        ok &= df["status_0"].fillna("DONE").eq("DONE") & df["status_1"].fillna("DONE").eq("DONE")
    df = df[ok].copy()
    df["winner"] = np.select(
        [df.reward_0 > df.reward_1, df.reward_1 > df.reward_0], [0, 1], default=-1
    )
    print(f"[load] {len(df)} matchs valides (sur {n0} lignes) depuis {path.name}")
    return df.reset_index(drop=True)


# --------------------------------------------------------------------------- #
# Deck features
# --------------------------------------------------------------------------- #
def deck_energy_type(deck: list[int]) -> str:
    """Dominant typed energy of the deck; 'Colorless' if none."""
    counts = Counter(ENERGY_TYPES[c] for c in deck if c in ENERGY_TYPES)
    if not counts:
        return "Colorless"
    return counts.most_common(1)[0][0]


def deck_archetype(deck: list[int], names: dict[int, str]) -> str:
    """Main attacker: most-copied 'ex' Pokémon, else most-copied Pokémon."""
    poke = Counter(c for c in deck if card_category(c) == "pokemon")
    if not poke:
        return "Unknown"
    ex = {c: n for c, n in poke.items() if " ex" in names.get(c, "")}
    pool = ex or poke
    best = max(pool.items(), key=lambda kv: (kv[1], -kv[0]))[0]
    return names.get(best, f"card_{best}")


def to_player_long(matches: pd.DataFrame, names: dict[int, str] | None = None) -> pd.DataFrame:
    """2 rows per match: one per seat, with own & opponent deck features."""
    names = names if names is not None else load_card_names()
    rows = []
    for m in matches.itertuples(index=False):
        decks = (m.deck_0, m.deck_1)
        players = (m.player_0, m.player_1)
        for seat in (0, 1):
            opp = 1 - seat
            rows.append({
                "episode_id": m.episode_id,
                "seat": seat,
                "player": players[seat],
                "opponent": players[opp],
                "deck": decks[seat],
                "opp_deck": decks[opp],
                "won": int(m.winner == seat),
                "draw": int(m.winner == -1),
                "is_first": (np.nan if pd.isna(m.first_player)
                             else int(m.first_player == seat)),
                "n_turns": m.n_turns,
                "n_steps": m.n_steps,
            })
    long = pd.DataFrame(rows)
    type_cache, arch_cache = {}, {}

    def _t(d):
        k = tuple(sorted(d))
        if k not in type_cache:
            type_cache[k] = deck_energy_type(d)
        return type_cache[k]

    def _a(d):
        k = tuple(sorted(d))
        if k not in arch_cache:
            arch_cache[k] = deck_archetype(d, names)
        return arch_cache[k]

    long["deck_type"] = long["deck"].map(_t)
    long["opp_deck_type"] = long["opp_deck"].map(_t)
    long["archetype"] = long["deck"].map(_a)
    long["opp_archetype"] = long["opp_deck"].map(_a)
    long["deck_cards"] = long["deck"].map(lambda d: sorted(set(d)))
    return long


# --------------------------------------------------------------------------- #
# Stats & output helpers
# --------------------------------------------------------------------------- #
def wilson_ci(wins: float, n: float, z: float = 1.96) -> tuple[float, float]:
    """95 % Wilson score interval for a proportion."""
    if n == 0:
        return (math.nan, math.nan)
    p = wins / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (centre - half, centre + half)


def rate_table(df: pd.DataFrame, by: str | list[str], min_games: int = MIN_GAMES) -> pd.DataFrame:
    """Win-rate per group with games count and 95 % CI."""
    g = df.groupby(by).agg(games=("won", "size"), wins=("won", "sum")).reset_index()
    g = g[g.games >= min_games].copy()
    g["win_rate"] = g.wins / g.games
    ci = g.apply(lambda r: wilson_ci(r.wins, r.games), axis=1)
    g["ci_low"] = [c[0] for c in ci]
    g["ci_high"] = [c[1] for c in ci]
    return g.sort_values("games", ascending=False).reset_index(drop=True)


def save_json(obj, name: str) -> Path:
    ANALYTICS_DIR.mkdir(parents=True, exist_ok=True)
    out = ANALYTICS_DIR / name
    if isinstance(obj, pd.DataFrame):
        obj = obj.replace({np.nan: None}).to_dict(orient="records")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, default=_json_default)
    print(f"[save] {out.relative_to(PROJECT_ROOT)}")
    return out


def _json_default(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return None if np.isnan(o) else float(o)
    if isinstance(o, (np.ndarray, set, tuple)):
        return list(o)
    raise TypeError(type(o))


# --------------------------------------------------------------------------- #
# Plot style (palette validated for colour-blind safety)
# --------------------------------------------------------------------------- #
SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100",
          "#e87ba4", "#008300", "#6250d6", "#e34948"]
TEXT, TEXT_2, GRID, SURFACE = "#0b0b0b", "#52514e", "#e4e3df", "#fcfcfb"
DIVERGING = ["#e34948", "#f0efec", "#2a78d6"]  # red (<50 %) / gray / blue (>50 %)


def setup_plot():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({
        "figure.facecolor": SURFACE, "axes.facecolor": SURFACE,
        "axes.edgecolor": GRID, "axes.labelcolor": TEXT_2,
        "xtick.color": TEXT_2, "ytick.color": TEXT_2, "text.color": TEXT,
        "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8,
        "axes.spines.top": False, "axes.spines.right": False,
        "axes.prop_cycle": matplotlib.cycler(color=SERIES),
        "font.size": 10, "axes.titlesize": 12, "axes.titleweight": "bold",
        "figure.dpi": 110, "savefig.bbox": "tight",
    })
    FIGURES_DIR.mkdir(parents=True, exist_ok=True)
    return plt


def save_fig(fig, name: str) -> Path:
    out = FIGURES_DIR / name
    fig.savefig(out)
    print(f"[fig]  {out.relative_to(PROJECT_ROOT)}")
    return out
