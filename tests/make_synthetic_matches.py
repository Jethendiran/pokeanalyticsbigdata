"""Generate a SYNTHETIC matches table that follows docs/DATA_CONTRACT.md.

For testing the analytics / ML pipeline before the real ingestion is ready.
The numbers it produces are fake: never use them in the report.

    python tests/make_synthetic_matches.py --n 3000
    POKE_MATCHES=data/processed/matches_synthetic.parquet python -m analytics.run_all
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "processed" / "matches_synthetic.parquet"

# (main ex, support pokémon, energy id, hidden strength)
ARCHETYPES = [
    (121, [119, 120, 140], 5, 0.35),    # Dragapult ex / Psychic
    (747, [745, 746, 343], 5, 0.25),    # Mega Gardevoir ex / Psychic
    (381, [379, 380, 387], 6, 0.20),    # Cynthia's Garchomp ex / Fighting
    (63, [58, 174, 140], 4, 0.15),      # Raging Bolt ex / Lightning
    (648, [646, 647, 649], 7, 0.10),    # Marnie's Grimmsnarl ex / Darkness
    (1031, [1030, 597, 104], 3, 0.05),  # Mega Starmie ex / Water
    (861, [860, 506, 104], 3, 0.00),    # Mega Froslass ex / Water
    (96, [108, 117, 235], 1, -0.05),    # Teal Mask Ogerpon ex / Grass
    (678, [677, 673, 674], 6, -0.10),   # Mega Lucario ex / Fighting
    (431, [400, 401, 463], 7, -0.15),   # Team Rocket's Mewtwo ex / Darkness
    (190, [169, 184, 174], 8, -0.20),   # Archaludon ex / Metal
    (828, [827, 829, 112], 7, -0.25),   # Mega Sharpedo ex / Darkness
]
TRAINERS = [1079, 1086, 1097, 1121, 1123, 1182, 1185, 1190, 1194, 1213,
            1227, 1231, 1242, 1152, 1166, 1174, 1088, 1120, 1080]
WEAKNESS = {5: 7, 7: 6, 6: 5, 3: 4, 4: 6, 1: 2, 8: 2}  # energy -> weak to energy


def build_deck(rng, arch):
    main, support, energy, _ = arch
    deck = [main] * 3 + [s for s in support for _ in range(rng.integers(1, 4))]
    deck += list(rng.choice(TRAINERS, size=30, replace=True))
    deck += [energy] * (60 - len(deck))
    return sorted(int(x) for x in deck[:60])


def main(n: int, seed: int):
    rng = np.random.default_rng(seed)
    players = [f"agent_{i:02d}" for i in range(40)]
    skill = dict(zip(players, rng.normal(0, 0.6, len(players))))
    rows = []
    for i in range(n):
        p0, p1 = rng.choice(players, 2, replace=False)
        a0, a1 = rng.choice(len(ARCHETYPES), 2)
        A0, A1 = ARCHETYPES[a0], ARCHETYPES[a1]
        first = int(rng.integers(0, 2))
        logit = (skill[p0] - skill[p1]) + 2 * (A0[3] - A1[3]) + (0.25 if first == 0 else -0.25)
        logit += 0.5 * (WEAKNESS.get(A1[2]) == A0[2]) - 0.5 * (WEAKNESS.get(A0[2]) == A1[2])
        w0 = rng.random() < 1 / (1 + np.exp(-logit))
        turns = int(np.clip(rng.gamma(4, 2.5) + 2, 2, 40))
        rows.append({
            "episode_id": 90_000_000 + i,
            "player_0": p0, "player_1": p1,
            "reward_0": 1 if w0 else -1, "reward_1": -1 if w0 else 1,
            "deck_0": build_deck(rng, A0), "deck_1": build_deck(rng, A1),
            "n_steps": turns * int(rng.integers(8, 20)),
            "n_turns": turns, "first_player": first,
            "status_0": "DONE", "status_1": "DONE",
            "source_date": "SYNTHETIC",
        })
    OUT.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_parquet(OUT, index=False)
    print(f"[synthetic] {n} matchs FACTICES -> {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=3000)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    main(a.n, a.seed)
