"""Predict the winner of a match from pre-game information only.

Features (no leakage: nothing that happens during the game is used)
  - card count difference between the two decklists (deck_0 - deck_1)
  - deck type / archetype difference (one-hot)
  - who plays first (+1 / -1 / 0 if unknown)
  - player strength: smoothed win-rate difference, computed on the TRAIN set only

Models compared with 5-fold CV + a 20 % hold-out:
  baselines (majority, "first player wins"), Logistic Regression,
  Random Forest, Histogram Gradient Boosting.

    python -m machine_learning.train_model
Outputs: data/analytics/model_metrics.json, predictions.json,
         machine_learning/models/winner_model.joblib, reports/figures/model_*.png
"""
from __future__ import annotations

import time
from collections import Counter
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (accuracy_score, confusion_matrix, f1_score,
                             log_loss, roc_auc_score, roc_curve)
from sklearn.model_selection import StratifiedKFold, train_test_split
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from analytics.common import (deck_archetype, deck_energy_type, load_card_names,
                              load_matches, save_fig, save_json, setup_plot,
                              SERIES, TEXT_2)

MODEL_DIR = Path(__file__).resolve().parent / "models"
SEED = 42


class FeatureBuilder:
    """Fit on training matches, then transform any matches table."""

    def __init__(self, names: dict[int, str], prior_games: int = 10):
        self.names = names
        self.prior = prior_games

    def fit(self, m: pd.DataFrame) -> "FeatureBuilder":
        self.cards = sorted({c for d in pd.concat([m.deck_0, m.deck_1]) for c in d})
        self._cidx = {c: i for i, c in enumerate(self.cards)}
        self.types = sorted(set(m.deck_0.map(deck_energy_type)) | set(m.deck_1.map(deck_energy_type)))
        arch = pd.concat([m.deck_0, m.deck_1]).map(lambda d: deck_archetype(d, self.names))
        self.archetypes = arch.value_counts().loc[lambda s: s >= 10].index.tolist()
        # player strength = smoothed win-rate on train
        wins, games = Counter(), Counter()
        for p0, p1, w in zip(m.player_0, m.player_1, m.winner):
            games[p0] += 1; games[p1] += 1
            wins[p0] += w == 0; wins[p1] += w == 1
        self.wins, self.games = wins, games
        self.player_wr = {p: (wins[p] + 0.5 * self.prior) / (games[p] + self.prior) for p in games}
        self.feature_names = (
            [f"card:{self.names.get(c, c)} [{c}]" for c in self.cards]
            + [f"type:{t}" for t in self.types]
            + [f"arch:{a}" for a in self.archetypes]
            + ["first_player", "player_strength_diff"]
        )
        return self

    def _deck_vec(self, deck):
        cidx = self._cidx
        v = np.zeros(len(self.cards) + len(self.types) + len(self.archetypes))
        for c, k in Counter(deck).items():
            if c in cidx:
                v[cidx[c]] = k
        t = deck_energy_type(deck)
        if t in self.types:
            v[len(self.cards) + self.types.index(t)] = 1
        a = deck_archetype(deck, self.names)
        if a in self.archetypes:
            v[len(self.cards) + len(self.types) + self.archetypes.index(a)] = 1
        return v

    def _strength(self, player, own_win=None):
        if own_win is None:  # unseen match: plain smoothed win-rate
            return self.player_wr.get(player, 0.5)
        # leave-one-out: remove this match's own result (avoids target leakage)
        w, g = self.wins[player] - own_win, self.games[player] - 1
        return (w + 0.5 * self.prior) / (g + self.prior)

    def transform(self, m: pd.DataFrame, loo: bool = False) -> np.ndarray:
        X = np.zeros((len(m), len(self.feature_names)))
        for i, r in enumerate(m.itertuples(index=False)):
            X[i, :-2] = self._deck_vec(r.deck_0) - self._deck_vec(r.deck_1)
            if pd.notna(r.first_player):
                X[i, -2] = 1 if r.first_player == 0 else -1
            if loo:
                X[i, -1] = (self._strength(r.player_0, int(r.winner == 0))
                            - self._strength(r.player_1, int(r.winner == 1)))
            else:
                X[i, -1] = self._strength(r.player_0) - self._strength(r.player_1)
        return X


def swap_seats(m: pd.DataFrame) -> pd.DataFrame:
    """Mirror each match (seat 0 <-> seat 1) to remove seat bias."""
    s = m.copy()
    s[["player_0", "player_1"]] = m[["player_1", "player_0"]].to_numpy()
    s["deck_0"], s["deck_1"] = m["deck_1"], m["deck_0"]
    s["winner"] = 1 - m["winner"]
    s["first_player"] = 1 - m["first_player"]
    return s


def models() -> dict:
    return {
        "logistic_regression": make_pipeline(
            StandardScaler(), LogisticRegression(C=0.05, max_iter=2000)),
        "random_forest": RandomForestClassifier(
            n_estimators=300, min_samples_leaf=5, n_jobs=-1, random_state=SEED),
        "gradient_boosting": HistGradientBoostingClassifier(
            max_iter=300, learning_rate=0.05, max_leaf_nodes=15,
            l2_regularization=1.0, early_stopping=True, random_state=SEED),
    }


def scores(y, proba) -> dict:
    pred = (proba >= 0.5).astype(int)
    return {"accuracy": accuracy_score(y, pred), "f1": f1_score(y, pred),
            "roc_auc": roc_auc_score(y, proba), "log_loss": log_loss(y, np.clip(proba, 1e-6, 1 - 1e-6))}


def fit_predict(model, fb_names, train: pd.DataFrame, test: pd.DataFrame):
    train_aug = pd.concat([train, swap_seats(train)], ignore_index=True)
    fb = FeatureBuilder(fb_names).fit(train)
    Xtr, ytr = fb.transform(train_aug, loo=True), (train_aug.winner == 0).astype(int).to_numpy()
    est = clone(model).fit(Xtr, ytr)
    return est, fb, est.predict_proba(fb.transform(test))[:, 1]


def baselines(train, test) -> dict:
    y = (test.winner == 0).astype(int).to_numpy()
    p_major = np.full(len(test), (train.winner == 0).mean())
    out = {"majority": {"accuracy": accuracy_score(y, (p_major >= 0.5).astype(int)), "roc_auc": 0.5}}
    if test.first_player.notna().all():
        fp_wr = (train.winner == train.first_player).mean()
        p_fp = np.where(test.first_player == 0, fp_wr, 1 - fp_wr)
        out["first_player"] = scores(y, p_fp)
    return out


def plot_results(cv: pd.DataFrame, y_test, proba_by_model: dict, best: str):
    plt = setup_plot()
    fig, ax = plt.subplots(figsize=(5.5, 5))
    for i, (name, p) in enumerate(proba_by_model.items()):
        fpr, tpr, _ = roc_curve(y_test, p)
        ax.plot(fpr, tpr, lw=2, color=SERIES[i], label=f"{name} (AUC {roc_auc_score(y_test, p):.3f})")
    ax.plot([0, 1], [0, 1], ls="--", color=TEXT_2, lw=1, label="hasard")
    ax.set_xlabel("Taux de faux positifs")
    ax.set_ylabel("Taux de vrais positifs")
    ax.set_title("Courbes ROC (hold-out 20 %)")
    ax.legend(frameon=False, fontsize=8, loc="lower right")
    save_fig(fig, "model_roc.png")

    cm = confusion_matrix(y_test, (proba_by_model[best] >= 0.5).astype(int))
    fig, ax = plt.subplots(figsize=(4, 3.6))
    ax.imshow(cm, cmap="Blues")
    for (i, j), v in np.ndenumerate(cm):
        ax.text(j, i, int(v), ha="center", va="center",
                color="white" if v > cm.max() / 2 else "#0b0b0b")
    ax.set_xticks([0, 1], ["Joueur 1 gagne", "Joueur 0 gagne"])
    ax.set_yticks([0, 1], ["Joueur 1 gagne", "Joueur 0 gagne"])
    ax.set_xlabel("Prédit"); ax.set_ylabel("Réel"); ax.grid(False)
    ax.set_title(f"Matrice de confusion — {best}")
    save_fig(fig, "model_confusion.png")


def top_features(est, feature_names, n=15) -> pd.DataFrame:
    if hasattr(est, "named_steps"):
        coef = est.named_steps["logisticregression"].coef_[0]
    elif hasattr(est, "feature_importances_"):
        coef = est.feature_importances_
    else:
        return pd.DataFrame()
    df = pd.DataFrame({"feature": feature_names, "weight": coef})
    df["abs"] = df.weight.abs()
    return df.nlargest(n, "abs").drop(columns="abs")


def sample_decks(m: pd.DataFrame, names: dict[int, str], top: int = 20) -> list[dict]:
    """Most-played exact decklist for each of the `top` most common archetypes."""
    decks = pd.DataFrame({"deck": pd.concat([m.deck_0, m.deck_1], ignore_index=True)})
    decks["key"] = decks.deck.map(lambda d: tuple(sorted(d)))
    decks["archetype"] = decks.deck.map(lambda d: deck_archetype(d, names))
    decks["type"] = decks.deck.map(deck_energy_type)
    out = []
    for arch, g in decks.groupby("archetype"):
        key = g.key.value_counts().index[0]
        out.append({"archetype": arch, "type": g.type.iloc[0], "games": len(g),
                    "deck": list(key)})
    return sorted(out, key=lambda r: -r["games"])[:top]


def run(matches: pd.DataFrame | None = None) -> dict:
    names = load_card_names()
    m = matches if matches is not None else load_matches()
    m = m[m.winner >= 0].reset_index(drop=True)
    if len(m) < 200:
        raise ValueError(f"Trop peu de matchs pour entraîner un modèle ({len(m)})")
    train, test = train_test_split(m, test_size=0.2, random_state=SEED, stratify=m.winner)

    # 5-fold CV on the training set to compare models
    skf = StratifiedKFold(n_splits=5, shuffle=True, random_state=SEED)
    rows = []
    for name, model in models().items():
        for fold, (a, b) in enumerate(skf.split(train, train.winner)):
            tr, va = train.iloc[a], train.iloc[b]
            _, _, p = fit_predict(model, names, tr, va)
            rows.append({"model": name, "fold": fold, **scores((va.winner == 0).astype(int), p)})
        print(f"[cv] {name} ok")
    cv = pd.DataFrame(rows)
    cv_summary = cv.groupby("model").agg(["mean", "std"]).drop(columns="fold")
    cv_summary.columns = [f"{a}_{b}" for a, b in cv_summary.columns]
    best = cv_summary.roc_auc_mean.idxmax()

    # Hold-out evaluation for every model, keep the best one
    y_test = (test.winner == 0).astype(int).to_numpy()
    holdout, probas, fitted = {}, {}, {}
    timing = {}
    for name, model in models().items():
        t0 = time.perf_counter()
        est, fb, p = fit_predict(model, names, train, test)
        timing[name] = {"fit_predict_s": round(time.perf_counter() - t0, 3)}
        holdout[name] = scores(y_test, p)
        probas[name], fitted[name] = p, (est, fb)
    holdout.update({f"baseline_{k}": v for k, v in baselines(train, test).items()})

    est, fb = fitted[best]
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    joblib.dump({"model": est, "features": fb}, MODEL_DIR / "winner_model.joblib")
    timing["model_file_mb"] = round((MODEL_DIR / "winner_model.joblib").stat().st_size / 1e6, 2)
    save_json(sample_decks(m, names), "sample_decks.json")

    feats = top_features(est, fb.feature_names)
    metrics = {
        "n_matches": len(m), "n_train": len(train), "n_test": len(test),
        "best_model": best,
        "cv": cv_summary.reset_index().to_dict(orient="records"),
        "holdout": holdout,
        "top_features": feats.to_dict(orient="records"),
        "timing": timing,
    }
    save_json(metrics, "model_metrics.json")
    preds = test[["episode_id", "player_0", "player_1", "winner"]].copy()
    preds["proba_player0_wins"] = probas[best]
    preds["predicted_winner"] = (probas[best] < 0.5).astype(int)
    preds["correct"] = preds.predicted_winner == preds.winner
    save_json(preds, "predictions.json")
    plot_results(cv, y_test, probas, best)

    print("\n=== Hold-out ===")
    print(pd.DataFrame(holdout).T.round(3).to_string())
    print(f"\nMeilleur modèle (AUC CV) : {best}")
    if not feats.empty:
        print("\nVariables les plus influentes :")
        print(feats.round(3).to_string(index=False))
    return metrics


def predict_match(deck_0, deck_1, player_0="?", player_1="?", first_player=None) -> float:
    """Probability that player 0 wins. Used by the API / dashboard."""
    bundle = joblib.load(MODEL_DIR / "winner_model.joblib")
    row = pd.DataFrame([{"deck_0": list(deck_0), "deck_1": list(deck_1),
                         "player_0": player_0, "player_1": player_1,
                         "first_player": first_player}])
    return float(bundle["model"].predict_proba(bundle["features"].transform(row))[0, 1])


if __name__ == "__main__":
    run()
