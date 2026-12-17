"""Turn benchmarks/results/results.json into docs/BENCHMARK.md + docs/benchmark/*.png.

    python -m benchmarks.make_report
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from analytics.common import GRID, SERIES, TEXT_2, setup_plot

ROOT = Path(__file__).resolve().parents[1]
RES = json.loads((ROOT / "benchmarks" / "results" / "results.json").read_text(encoding="utf-8"))
OUT_MD = ROOT / "docs" / "BENCHMARK.md"
FIG = ROOT / "docs" / "benchmark"
FIG.mkdir(parents=True, exist_ok=True)
plt = setup_plot()


def save(fig, name):
    fig.savefig(FIG / name)
    plt.close(fig)
    return f"benchmark/{name}"


def table(headers, rows) -> str:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---:" if i else "---" for i in range(len(headers))) + "|"]
    out += ["| " + " | ".join("—" if v is None else str(v) for v in r) + " |" for r in rows]
    return "\n".join(out)


def pct(x):
    return "—" if x is None else f"{x:.1%}"


md: list[str] = []
m = RES["machine"]
md += ["# Benchmark — PokéAnalytics", "",
       "Mesures produites par `python -m benchmarks.run_benchmark` puis mises en forme par "
       "`python -m benchmarks.make_report`. Les chiffres bruts sont dans "
       "[`benchmarks/results/results.json`](../benchmarks/results/results.json).", "",
       "## Environnement de mesure", "",
       table(["", "Valeur"], [["CPU", m["cpu"]], ["Cœurs (physiques / logiques)", f"{m['physical_cores']} / {m['logical_cores']}"],
                              ["RAM", f"{m['ram_gb']} Go"], ["OS", m["os"]], ["Python", m["python"]], ["Date", m["date"]]]), ""]

# ----------------------------------------------------------------- dataset ---
ing = RES.get("ingestion")
if ing:
    full = ing.get("full_run") or {}
    md += ["## 1. Ingestion : JSON brut → table `matches`", "",
           f"Dataset Kaggle *pokemon-tcg-ai-battle-episodes-2026-07-15* : **{full.get('files', '?')} épisodes, "
           f"{full.get('raw_gb', '?')} Go de JSON** (≈ 4,5 Mo par épisode : chaque step contient l'état complet du plateau). "
           f"Le parsing parallèle (`processing/build_battle_dataset.py`) les réduit à un Parquet de "
           f"**{full.get('parquet_mb', '?')} Mo** (une ligne par match), soit un facteur de compression "
           "≈ " + f"{round(full.get('raw_gb', 0) * 1000 / max(full.get('parquet_mb', 1), 0.01)):,}".replace(",", " ") + "×.", "",
           f"Run complet : **{full.get('seconds')} s** avec {full.get('workers')} processus "
           f"({full.get('episodes_per_s')} épisodes/s, {full.get('mb_per_s')} Mo/s), {full.get('failed', 0)} fichier en échec.", "",
           f"Passage à l'échelle mesuré sur un échantillon de {ing['files']} épisodes ({ing['sample_gb']} Go, cache disque chaud) :", "",
           table(["Processus", "Temps (s)", "Épisodes/s", "Mo/s", "Speed-up", "Efficacité"],
                 [[r["workers"], r["seconds"], r["episodes_per_s"], r["mb_per_s"], f"×{r['speedup']}", pct(r["efficiency"])]
                  for r in ing["scaling"]]), ""]
    fig, ax = plt.subplots(figsize=(6, 3.6))
    w = [r["workers"] for r in ing["scaling"]]
    ax.plot(w, w, ls="--", color=TEXT_2, lw=1.5, label="idéal (linéaire)")
    ax.plot(w, [r["speedup"] for r in ing["scaling"]], marker="o", ms=8, lw=2, color=SERIES[0], label="mesuré")
    for r in ing["scaling"]:
        ax.annotate(f"×{r['speedup']}", (r["workers"], r["speedup"]), textcoords="offset points", xytext=(6, -12), fontsize=9, color=TEXT_2)
    ax.set_xticks(w); ax.set_xlabel("Processus"); ax.set_ylabel("Speed-up")
    ax.set_title("Ingestion : speed-up vs nombre de processus"); ax.legend(frameon=False)
    md += [f"![Speed-up ingestion]({save(fig, 'ingestion_speedup.png')})", "",
           f"**Lecture.** Le gain plafonne vers {ing['scaling'][-1]['speedup']}× : le CPU n'a que "
           f"{m['physical_cores']} cœurs physiques (au-delà de 4 processus, l'hyper-threading n'apporte rien) "
           "et `json.load` sur des fichiers de plusieurs Mo est limité par la bande passante mémoire. "
           "Pistes : parser en streaming (ne lire que `info`, `rewards`, `steps[1]` et le dernier step), "
           "ou utiliser le processeur Rust de l'équipe (`rust_processor/`) et `orjson`.", ""]

# ---------------------------------------------------------------- pipeline ---
pipe = RES.get("pipeline")
if pipe:
    labels = {"load_parquet": "Lecture Parquet", "player_long_table": "Table joueur-match (×2)",
              "win_rate": "Win-rates + IC de Wilson", "deck_analysis_kmeans": "Cartes + K-Means decks",
              "matchups": "Matrices de matchups", "ml_train_cv_holdout": "ML : CV 5 folds × 3 modèles + hold-out"}
    st = pipe["stages_s"]
    md += ["## 2. Pipeline analytique (dataset complet)", "",
           f"{pipe['matches']} matchs valides → {pipe['player_rows']} lignes joueur-match. Durée totale : **{pipe['total_s']} s**.", "",
           table(["Étape", "Temps (s)", "Part"], [[labels.get(k, k), v, pct(v / pipe["total_s"])] for k, v in st.items()]), ""]
    fig, ax = plt.subplots(figsize=(6.5, 3.2))
    items = list(st.items())[::-1]
    ax.barh([labels.get(k, k) for k, _ in items], [v for _, v in items], color=SERIES[0], height=0.6)
    for i, (_, v) in enumerate(items):
        ax.text(v + 0.3, i, f"{v} s", va="center", fontsize=9, color=TEXT_2)
    ax.set_xlabel("secondes"); ax.set_title("Temps par étape du pipeline"); ax.grid(axis="y", visible=False)
    md += [f"![Pipeline]({save(fig, 'pipeline_stages.png')})", "",
           "L'entraînement ML représente l'essentiel du temps (15 entraînements en validation croisée + 3 sur le "
           "train complet, chacun sur le jeu augmenté par inversion des sièges). Les analyses descriptives tiennent en quelques secondes : "
           "à cette volumétrie (≈ 5 000 matchs après agrégation) pandas suffit, Spark n'apporterait que du surcoût. "
           "Le vrai volume (21 Go) est absorbé à l'ingestion.", ""]

# --------------------------------------------------------------------- ML ----
ml = RES.get("ml")
if ml:
    names = {"logistic_regression": "Régression logistique", "random_forest": "Random Forest",
             "gradient_boosting": "Gradient Boosting", "baseline_majority": "Baseline : classe majoritaire",
             "baseline_first_player": "Baseline : le 1er joueur gagne"}
    cv = {r["model"]: r for r in ml["cv"]}
    rows = []
    for k, h in ml["holdout"].items():
        c = cv.get(k)
        rows.append([("**%s**" % names.get(k, k)) if k == ml["best_model"] else names.get(k, k),
                     f"{c['roc_auc_mean']:.3f} ± {c['roc_auc_std']:.3f}" if c else "—",
                     pct(h.get("accuracy")), f"{h['f1']:.3f}" if h.get("f1") is not None else "—",
                     f"{h['roc_auc']:.3f}", f"{h['log_loss']:.3f}" if h.get("log_loss") is not None else "—",
                     (ml.get("timing") or {}).get(k, {}).get("fit_predict_s")])
    md += ["## 3. Machine Learning : prédire le vainqueur avant la partie", "",
           "Variables connues **avant** le match uniquement : composition des deux decks (différence carte par carte), "
           "type d'énergie et archétype, siège, et niveau des joueurs (win-rate lissé calculé sur le train, en leave-one-out "
           "pour éviter toute fuite de la cible). "
           f"Train : {ml['n_train']} matchs, test : {ml['n_test']} matchs (hold-out stratifié 20 %, jamais vus).", "",
           table(["Modèle", "AUC (CV 5 folds)", "Accuracy test", "F1 test", "AUC test", "Log-loss test", "Entraînement (s)"], rows), ""]
    fig, ax = plt.subplots(figsize=(6.5, 3.2))
    order = [k for k in ml["holdout"]][::-1]
    vals = [ml["holdout"][k]["accuracy"] for k in order]
    colors = [SERIES[0] if k == ml["best_model"] else (GRID if k.startswith("baseline") else "#9ec5f0") for k in order]
    colors = [SERIES[0] if k == ml["best_model"] else (TEXT_2 if k.startswith("baseline") else "#9ec5f0") for k in order]
    ax.scatter(vals, [names.get(k, k) for k in order], s=90, color=colors, zorder=3)
    for i, v in enumerate(vals):
        ax.text(v + 0.003, i, f"{v:.1%}", va="center", fontsize=9, color=TEXT_2)
    ax.set_xlim(0.5, max(vals) + 0.03); ax.set_xlabel("Accuracy sur le hold-out (dot plot, axe à partir de 50 %)")
    ax.set_title("Modèles vs baselines"); ax.grid(axis="y", visible=False)
    md += [f"![Accuracy]({save(fig, 'ml_accuracy.png')})", ""]
    for f in ("model_roc.png", "model_confusion.png"):
        src = ROOT / "reports" / "figures" / f
        if src.exists():
            shutil.copy(src, FIG / f)
    best = ml["holdout"][ml["best_model"]]
    base = ml["holdout"].get("baseline_majority", {}).get("accuracy", 0.5)
    md += ['<p><img src="benchmark/model_roc.png" width="48%"> <img src="benchmark/model_confusion.png" width="40%"></p>', "",
           f"**Lecture.** Le meilleur modèle ({names[ml['best_model']]}) atteint **{pct(best['accuracy'])}** de bonnes prédictions "
           f"contre {pct(base)} pour la baseline (toujours prédire « le joueur 0 gagne », qui joue toujours en premier dans cet environnement), "
           f"soit **+{(best['accuracy'] - base) * 100:.1f} points**, et une AUC de {best['roc_auc']:.3f}. "
           "Un match de JCC garde une forte part d'aléa (pioche) : l'objectif réaliste est un avantage net sur les baselines, pas une précision de 90 %. "
           "La variable de loin la plus importante est l'écart de niveau entre les joueurs, suivie de quelques cartes dresseur "
           "(Enhanced Hammer, Nighttime Mine…).", "",
           "### Coût de l'inférence (en process)", "",
           f"Chargement du modèle : {ml['model_load_s']} s ({(ml.get('timing') or {}).get('model_file_mb', '?')} Mo). "
           f"Prédiction unitaire : p50 **{ml['single_prediction_ms']['p50']} ms**, p95 {ml['single_prediction_ms']['p95']} ms.", "",
           table(["Taille du batch", "Temps (ms)", "Prédictions/s"], [[b["batch"], b["ms"], b["predictions_per_s"]] for b in ml["batch"]]), ""]
    before = RES.get("ml_before_njobs_fix")
    if before:
        md += [f"**Optimisation trouvée par le benchmark.** Le Random Forest est entraîné avec `n_jobs=-1` ; servi tel quel, "
               f"chaque prédiction unitaire démarre un pool de threads : p50 = {before['single_prediction_ms']['p50']} ms. "
               f"En forçant `n_jobs=1` au chargement dans l'API, on descend à {ml['single_prediction_ms']['p50']} ms "
               f"(**×{before['single_prediction_ms']['p50'] / ml['single_prediction_ms']['p50']:.1f}**). "
               "Sur Cloud Run (1 vCPU par instance), le parallélisme se gagne en ajoutant des instances, pas des threads.", ""]

# ------------------------------------------------------------------- HTTP ----
def http_section(key, title, intro):
    h = RES.get(key)
    if not h:
        return []
    out = [f"### {title}", "", intro, ""]
    if h.get("cold_start"):
        out += ["Premier appel (cold start si l'instance était à zéro) : " + ", ".join(
            f"`{c['url'].split('//')[-1]}` {c.get('ms', 'erreur')} ms" for c in h["cold_start"]), ""]
    out += [table(["Service", "Endpoint", "Concurrence", "Req/s", "p50 (ms)", "p95 (ms)", "p99 (ms)", "Erreurs"],
                  [[r["service"], r["endpoint"], r["concurrency"], r["rps"], r["p50_ms"], r["p95_ms"], r["p99_ms"],
                    pct(r["error_rate"])] for r in h["runs"]]), ""]
    eps = list(dict.fromkeys((r["service"], r["endpoint"]) for r in h["runs"]))
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.6))
    for i, ep in enumerate(eps[:8]):
        rr = [r for r in h["runs"] if (r["service"], r["endpoint"]) == ep]
        c = [r["concurrency"] for r in rr]
        lab = f"{ep[0].split()[0]} {ep[1]}"
        axes[0].plot(c, [r["rps"] for r in rr], marker="o", ms=8, lw=2, color=SERIES[i], label=lab)
        axes[1].plot(c, [r["p95_ms"] for r in rr], marker="o", ms=8, lw=2, color=SERIES[i], label=lab)
    axes[0].set_title("Débit"); axes[0].set_ylabel("requêtes / s")
    axes[1].set_title("Latence p95"); axes[1].set_ylabel("ms"); axes[1].set_yscale("log")
    for ax in axes:
        ax.set_xscale("log"); ax.set_xticks([1, 10, 50], ["1", "10", "50"]); ax.set_xlabel("requêtes simultanées")
    axes[1].legend(frameon=False, fontsize=8, loc="upper left", bbox_to_anchor=(1.02, 1))
    out += [f"![{title}]({save(fig, key + '.png')})", ""]
    return out


md += ["## 4. Services HTTP", "",
       "Générateur de charge asynchrone (`benchmarks/load_test.py`, httpx) en boucle fermée : N clients envoient leur requête "
       "suivante dès la réponse reçue. 5 requêtes de chauffe par mesure ; seules les réponses 200 entrent dans les percentiles.", ""]
md += http_section("http_local", "4.1 En local (API ML, uvicorn 1 worker)",
                   "Mesure de référence sans réseau : elle isole le coût applicatif. L'API Rust n'est pas mesurée en local "
                   "(toolchain Rust absente de la machine) : elle l'est sur Cloud Run.")
before = RES.get("http_local_before_njobs_fix")
if before and RES.get("http_local"):
    def get(h, ep, c):
        return next((r for r in h["runs"] if r["endpoint"] == ep and r["concurrency"] == c), None)
    rows = []
    for c in (1, 10, 50):
        a, b = get(before, "POST /predict", c), get(RES["http_local"], "POST /predict", c)
        if a and b:
            rows.append([c, a["rps"], b["rps"], f"×{b['rps'] / a['rps']:.1f}", a["p95_ms"], b["p95_ms"]])
    md += ["Effet du correctif `n_jobs=1` sur `POST /predict` :", "",
           table(["Concurrence", "Req/s avant", "Req/s après", "Gain", "p95 avant (ms)", "p95 après (ms)"], rows), ""]

if RES.get("http_cloud_run"):
    md += http_section("http_cloud_run", "4.2 Sur Cloud Run (europe-west1)",
                       "Services déployés par `deploy/deploy.ps1` : 1 vCPU par instance, scale-to-zero, 5 instances max. "
                       "Les latences incluent le réseau client → région GCP (TLS, ~10-30 ms depuis la France). "
                       "À 50 clients, même `GET /` (qui ne fait rien) se dégrade : la limite vient surtout du client (un portable en Wi-Fi) "
                       "et des nouvelles instances que Cloud Run démarre, pas du code. L'API ML (CPU-bound, 1 vCPU, concurrence 40 par instance) "
                       "sature dès 10 clients à ~20 req/s par instance : c'est elle qu'il faudrait faire passer à l'échelle (plus d'instances, "
                       "`--min-instances 1` pour éviter les cold starts de 1,2 % d'erreurs observés).")
else:
    md += ["### 4.2 Sur Cloud Run", "",
           "> À compléter après déploiement : `.\\deploy\\deploy.ps1` puis "
           "`python -m benchmarks.run_benchmark --section http --deployed` et `python -m benchmarks.make_report`.", ""]

# ------------------------------------------------------- databases (cloud) ---
DBR = ROOT / "db_benchmark" / "results" / "latest.json"
if DBR.exists():
    db = json.loads(DBR.read_text(encoding="utf-8"))
    dm, qs = db["meta"], db["meta"]["queries"]
    order = [b for b in ("firestore", "mongodb", "bigquery") if b in db["backends"] and "error" not in db["backends"][b]]
    col = {"firestore": SERIES[0], "mongodb": SERIES[1], "bigquery": SERIES[2]}
    lab = {b: db["backends"][b]["label"] for b in order}

    def ms(v):
        return "—" if v is None else (f"{v / 1000:.2f} s" if v >= 1000 else f"{v:.0f} ms" if v >= 10 else f"{v:.1f} ms")

    def cost(c):
        if "reads" in c:
            return f"{c['reads']:,} lect.".replace(",", " ")
        if "bytes_billed" in c:
            return f"{c['bytes_billed'] / 1e6:.0f} Mo"
        return "—"

    md += ["## 5. Bases de données cloud : " + " vs ".join(lab.values()), "",
           f"Run : **{dm['runner']}**, région {dm['region']}, {dm['date'][:16].replace('T', ' ')} UTC. "
           f"Mêmes données dans chaque base ({dm['rows']['matches']} matchs + {dm['rows']['player_matches']} lignes joueur-match), "
           f"mêmes 7 requêtes métier, {dm['reps']} répétitions (3 pour les scans Firestore). "
           "Chaque réponse est comparée au résultat calculé par pandas : une base rapide mais fausse ne compte pas.", ""]
    md += [table(["", *lab.values()],
                 [["Chargement des données"] + [f"{db['backends'][b]['load'].get('seconds', '—')} s" for b in order],
                  ["Réponses exactes"] + [f"{sum(q['correct'] for q in db['backends'][b]['queries'].values())}/7" for b in order],
                  ["Connexion (1er appel)"] + [ms(db['backends'][b]['connect_ms']) for b in order]]), ""]
    rows = []
    for k, q in qs.items():
        rows.append([f"{k} · {q['label']}", q["stress"]] + [
            f"{ms(db['backends'][b]['queries'][k]['p50_ms'])} ({cost(db['backends'][b]['queries'][k].get('cost', {}))})" for b in order])
    md += ["Latence médiane (p50) et coût par requête :", "", table(["Requête", "Ce que ça teste", *lab.values()], rows), ""]

    fig, ax = plt.subplots(figsize=(9, 3.8))
    import numpy as _np
    x = _np.arange(len(qs)); w = 0.8 / len(order)
    for i, b in enumerate(order):
        vals = [db["backends"][b]["queries"][k]["p50_ms"] for k in qs]
        ax.bar(x + (i - (len(order) - 1) / 2) * w, vals, width=w * 0.92, color=col[b], label=lab[b])
    ax.set_yscale("log"); ax.set_yticks([10, 100, 1000], ["10 ms", "100 ms", "1 s"])
    ax.set_xticks(x, list(qs), fontsize=9); ax.set_ylabel("latence médiane")
    ax.set_title("Latence par requête (Cloud Run, même région)"); ax.legend(frameon=False); ax.grid(axis="x", visible=False)
    md += [f"![Bases de données]({save(fig, 'db_latency.png')})", ""]

    conc_rows = []
    for b in order:
        for c in db["backends"][b].get("concurrency", {}).get("Q1", []):
            conc_rows.append([lab[b], c["concurrency"], c["qps"], ms(c.get("p95_ms")), c["errors"]])
    md += ["Lecture par id (Q1) sous charge, depuis un seul conteneur Cloud Run (1 vCPU) :", "",
           table(["Base", "Requêtes simultanées", "Req/s", "p95", "Erreurs"], conc_rows), ""]

    loc = ROOT / "db_benchmark" / "results" / "local_laptop.json"
    if loc.exists():
        L = json.loads(loc.read_text(encoding="utf-8"))
        lrows = []
        for b in order:
            if b in L:
                cl = db["backends"][b]
                lrows.append([lab[b], "Chargement", f"{L[b]['load_s']} s", f"{cl['load'].get('seconds')} s",
                              f"×{L[b]['load_s'] / cl['load']['seconds']:.1f}" if cl['load'].get('seconds') else "—"])
                for k in ("Q1", "Q3"):
                    lrows.append([lab[b], k, ms(L[b][k]), ms(cl["queries"][k]["p50_ms"]), f"×{L[b][k] / cl['queries'][k]['p50_ms']:.1f}"])
        md += ["**Effet de l'emplacement du client.** Les mêmes mesures lancées depuis un portable en France (Wi-Fi) "
               "sont nettement plus lentes : c'est la raison pour laquelle le benchmark tourne en Cloud Run Job dans la région des bases.", "",
               table(["Base", "Mesure", "Depuis le portable", "Depuis Cloud Run", "Écart"], lrows), ""]

    md += ["**Lecture.**",
           "- **Firestore** est imbattable sur l'accès par clé (Q1 ≈ 14 ms) et les agrégations simples indexées (Q4, Q5), "
           "mais il n'a ni GROUP BY ni JOIN : Q3 et Q6 obligent à rapatrier les ~9 600 documents (≈ 2 s, 9 622 lectures facturées "
           "à chaque appel). Les agrégations filtrées exigent en plus des **index composites déclarés à l'avance**.",
           "- **BigQuery** a une latence quasi constante (~300 ms) quelle que soit la requête : c'est le coût fixe d'un job. "
           "Lent pour une lecture unitaire, mais c'est le seul des trois conçu pour le SQL analytique (GROUP BY / HAVING / JOIN) sur des To, et il charge "
           "les données le plus vite (load job Parquet). Chaque requête est facturée 10 Mo minimum.",
           "- **MongoDB Atlas** (pipeline $group côté serveur) : " + (
               "voir les colonnes ci-dessus." if "mongodb" in order else
               "code prêt et validé hors-ligne (mêmes réponses que pandas), mesure cloud en attente du cluster Atlas."), ""]

md += ["## 6. Conclusions", "",
       "- **Le volume est à l'ingestion** : 21 Go de JSON → 0,13 Mo de Parquet. C'est l'étape à paralléliser ; au-delà, "
       "tout le pipeline analytique + ML tient en moins d'une minute sur un portable.",
       "- **Le ML apporte un gain mesurable** sur les baselines, avec un modèle de 19 Mo servi en ~10 ms par prédiction.",
       "- **Le benchmark a trouvé un vrai problème** (thread-pool scikit-learn par requête) et l'a corrigé : débit ×3 sur `/predict`.",
       "- **Pour monter en charge** : sur Cloud Run, augmenter `--max-instances` (scalabilité horizontale), garder `concurrency` "
       "bas pour l'API ML (CPU-bound, GIL) et haut pour l'API Rust (I/O-bound vers Firestore) ; `--min-instances 1` supprime le "
       "cold start pour une démo.",
       "- **Le bon outil dépend de la requête** : Firestore pour servir l'application (lecture par id, temps réel), "
       "BigQuery pour l'analytique (GROUP BY sur tout l'historique), MongoDB comme compromis. Une architecture réaliste combine "
       "Firestore (opérationnel) + BigQuery (analytique), alimenté par l'ingestion.",
       "- **Côté Firestore**, les endpoints `/cards` et `/battles` font une requête par appel : un cache mémoire de quelques secondes "
       "dans l'API Rust réduirait la latence et le nombre de lectures facturées.", ""]

OUT_MD.write_text("\n".join(md), encoding="utf-8")
print(f"[report] {OUT_MD.relative_to(ROOT)} ({len(list(FIG.glob('*.png')))} figures)")
