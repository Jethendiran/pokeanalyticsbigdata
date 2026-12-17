"""Card usage & deck analysis.

- card_stats : inclusion rate, average copies, win-rate with vs without the card
- deck clustering (K-Means on card counts) -> data-driven archetypes

    python -m analytics.deck_analysis
"""
from __future__ import annotations

from collections import Counter

import numpy as np
import pandas as pd
from scipy import sparse
from sklearn.cluster import MiniBatchKMeans
from sklearn.decomposition import TruncatedSVD
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import normalize

from analytics.common import (ANALYTICS_DIR, MIN_GAMES, card_category, load_card_names,
                              load_matches, save_fig, save_json, setup_plot,
                              to_player_long, wilson_ci, SERIES, TEXT_2)


def card_stats(long: pd.DataFrame, names: dict[int, str]) -> pd.DataFrame:
    n_decks = len(long)
    base_wr = long.won.mean()
    total_wins = long.won.sum()
    games, wins, copies = Counter(), Counter(), Counter()
    for deck, won in zip(long.deck, long.won):
        for card, k in Counter(deck).items():
            games[card] += 1
            wins[card] += won
            copies[card] += k
    rows = []
    for card, g in games.items():
        w = wins[card]
        without_g = n_decks - g
        lo, hi = wilson_ci(w, g)
        rows.append({
            "card_id": int(card),
            "name": names.get(card, f"card_{card}"),
            "category": card_category(card),
            "decks": g,
            "inclusion_rate": g / n_decks,
            "avg_copies": copies[card] / g,
            "win_rate": w / g,
            "ci_low": lo, "ci_high": hi,
            "win_rate_without": ((total_wins - w) / without_g) if without_g else np.nan,
        })
    df = pd.DataFrame(rows)
    df["win_rate_delta"] = df.win_rate - df.win_rate_without
    df["reliable"] = df.decks >= MIN_GAMES
    print(f"[cards] {len(df)} cartes vues, win-rate de base {base_wr:.1%}")
    return df.sort_values("decks", ascending=False).reset_index(drop=True)


def plot_top_cards(cards: pd.DataFrame, top: int = 15):
    plt = setup_plot()
    d = cards[cards.category != "energy"].nlargest(top, "inclusion_rate").sort_values("inclusion_rate")
    fig, ax = plt.subplots(figsize=(7, 0.35 * len(d) + 1.2))
    ax.barh(d.name, d.inclusion_rate, color=SERIES[0], height=0.6)
    for y, v in enumerate(d.inclusion_rate):
        ax.text(v + 0.01, y, f"{v:.0%}", va="center", fontsize=8, color=TEXT_2)
    ax.set_xlim(0, 1.08)
    ax.xaxis.set_major_formatter(lambda v, _: f"{v:.0%}")
    ax.set_title(f"Les {top} cartes les plus jouées (% des decks)")
    ax.grid(axis="y", visible=False)
    save_fig(fig, "top_cards_usage.png")

    # Win-rate impact: cards with enough games, sorted by delta
    r = cards[cards.reliable & (cards.category != "energy")]
    if len(r) < 4:
        return
    d = pd.concat([r.nlargest(8, "win_rate_delta"), r.nsmallest(8, "win_rate_delta")])
    d = d.drop_duplicates("card_id").sort_values("win_rate_delta")
    fig, ax = plt.subplots(figsize=(7, 0.35 * len(d) + 1.2))
    colors = [SERIES[0] if v >= 0 else SERIES[7] for v in d.win_rate_delta]
    ax.barh(d.name, d.win_rate_delta, color=colors, height=0.6)
    ax.axvline(0, color=TEXT_2, lw=1)
    ax.xaxis.set_major_formatter(lambda v, _: f"{v:+.0%}")
    ax.set_xlabel("Écart de win-rate (avec la carte − sans la carte)")
    ax.set_title("Cartes associées à la victoire / à la défaite")
    ax.grid(axis="y", visible=False)
    save_fig(fig, "card_win_impact.png")


def cluster_decks(long: pd.DataFrame, names: dict[int, str], k_range=range(4, 13), seed: int = 0):
    """Cluster unique decklists on card counts; returns per-deck labels + cluster table."""
    decks = long.drop_duplicates(subset=["episode_id", "seat"]).copy()
    vocab = sorted({c for d in decks.deck for c in d})
    idx = {c: i for i, c in enumerate(vocab)}
    rows, cols, vals = [], [], []
    for r, d in enumerate(decks.deck):
        for c, k in Counter(d).items():
            rows.append(r); cols.append(idx[c]); vals.append(k)
    X = normalize(sparse.csr_matrix((vals, (rows, cols)), shape=(len(decks), len(vocab))))
    n_comp = min(30, X.shape[1] - 1)
    Z = TruncatedSVD(n_components=n_comp, random_state=seed).fit_transform(X)

    sample = np.random.default_rng(seed).choice(len(Z), size=min(5000, len(Z)), replace=False)
    best = None
    for k in k_range:
        if k >= len(Z):
            break
        km = MiniBatchKMeans(n_clusters=k, random_state=seed, n_init=5, batch_size=2048).fit(Z)
        s = silhouette_score(Z[sample], km.labels_[sample])
        if best is None or s > best[0]:
            best = (s, k, km)
    sil, k, km = best
    decks["cluster"] = km.labels_
    print(f"[clusters] k={k} (silhouette={sil:.3f})")

    table = []
    for c, g in decks.groupby("cluster"):
        cnt = Counter(card for d in g.deck for card in d if card_category(card) == "pokemon")
        top = [names.get(cid, str(cid)) for cid, _ in cnt.most_common(3)]
        lo, hi = wilson_ci(g.won.sum(), len(g))
        table.append({
            "cluster": int(c), "label": " / ".join(top[:2]), "top_pokemon": top,
            "decks": len(g), "share": len(g) / len(decks),
            "win_rate": g.won.mean(), "ci_low": lo, "ci_high": hi,
            "main_archetype": g.archetype.mode().iat[0],
            "main_type": g.deck_type.mode().iat[0],
        })
    table = pd.DataFrame(table).sort_values("decks", ascending=False)
    return decks[["episode_id", "seat", "cluster"]], table, {"k": int(k), "silhouette": float(sil)}, Z


def plot_clusters(Z, labels, table):
    plt = setup_plot()
    fig, ax = plt.subplots(figsize=(7, 5))
    order = table.cluster.tolist()
    for i, c in enumerate(order[:8]):
        m = labels == c
        lab = table.set_index("cluster").loc[c, "label"]
        ax.scatter(Z[m, 0], Z[m, 1], s=10, alpha=0.6, color=SERIES[i], label=lab,
                   edgecolors="none")
    other = ~np.isin(labels, order[:8])
    if other.any():
        ax.scatter(Z[other, 0], Z[other, 1], s=8, alpha=0.4, color="#b8b7b2", label="Autres")
    ax.set_xlabel("Composante 1")
    ax.set_ylabel("Composante 2")
    ax.set_title("Archétypes de decks détectés (K-Means, projection SVD)")
    ax.legend(fontsize=8, frameon=False, loc="best", markerscale=2)
    save_fig(fig, "deck_clusters.png")


def run(matches: pd.DataFrame | None = None, long: pd.DataFrame | None = None) -> dict:
    names = load_card_names()
    matches = matches if matches is not None else load_matches()
    long = long if long is not None else to_player_long(matches, names)

    cards = card_stats(long, names)
    save_json(cards, "card_stats.json")
    plot_top_cards(cards)

    labels, clusters, meta, Z = cluster_decks(long, names)
    save_json(clusters, "deck_clusters.json")
    save_json(meta, "deck_clusters_meta.json")
    labels.to_csv(ANALYTICS_DIR / "deck_cluster_labels.csv", index=False)
    plot_clusters(Z, labels.cluster.to_numpy(), clusters)
    return {"cards": len(cards), **meta}


if __name__ == "__main__":
    run()
