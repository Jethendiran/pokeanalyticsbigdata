# Benchmark — PokéAnalytics

Mesures produites par `python -m benchmarks.run_benchmark` puis mises en forme par `python -m benchmarks.make_report`. Les chiffres bruts sont dans [`benchmarks/results/results.json`](../benchmarks/results/results.json).

## Environnement de mesure

|  | Valeur |
|---|---:|
| CPU | Intel(R) Core(TM) i5-9300H CPU @ 2.40GHz |
| Cœurs (physiques / logiques) | 4 / 8 |
| RAM | 11.9 Go |
| OS | Windows-10-10.0.26300-SP0 |
| Python | 3.11.9 |
| Date | 2026-12-17T14:55:22+00:00 |

## 1. Ingestion : JSON brut → table `matches`

Dataset Kaggle *pokemon-tcg-ai-battle-episodes-2026-07-15* : **4825 épisodes, 21.471 Go de JSON** (≈ 4,5 Mo par épisode : chaque step contient l'état complet du plateau). Le parsing parallèle (`processing/build_battle_dataset.py`) les réduit à un Parquet de **0.13 Mo** (une ligne par match), soit un facteur de compression ≈ 165 162×.

Run complet : **187.78 s** avec 8 processus (25.7 épisodes/s, 114.3 Mo/s), 0 fichier en échec.

Passage à l'échelle mesuré sur un échantillon de 300 épisodes (1.383 Go, cache disque chaud) :

| Processus | Temps (s) | Épisodes/s | Mo/s | Speed-up | Efficacité |
|---|---:|---:|---:|---:|---:|
| 1 | 26.94 | 11.1 | 51.3 | ×1.0 | 100.0% |
| 2 | 18.26 | 16.4 | 75.7 | ×1.48 | 74.0% |
| 4 | 12.36 | 24.3 | 111.9 | ×2.18 | 55.0% |
| 8 | 12.31 | 24.4 | 112.3 | ×2.19 | 27.0% |

![Speed-up ingestion](benchmark/ingestion_speedup.png)

**Lecture.** Le gain plafonne vers 2.19× : le CPU n'a que 4 cœurs physiques (au-delà de 4 processus, l'hyper-threading n'apporte rien) et `json.load` sur des fichiers de plusieurs Mo est limité par la bande passante mémoire. Pistes : parser en streaming (ne lire que `info`, `rewards`, `steps[1]` et le dernier step), ou utiliser le processeur Rust de l'équipe (`rust_processor/`) et `orjson`.

## 2. Pipeline analytique (dataset complet)

4815 matchs valides → 9630 lignes joueur-match. Durée totale : **43.24 s**.

| Étape | Temps (s) | Part |
|---|---:|---:|
| Lecture Parquet | 0.31 | 0.7% |
| Table joueur-match (×2) | 0.19 | 0.4% |
| Win-rates + IC de Wilson | 1.64 | 3.8% |
| Cartes + K-Means decks | 5.96 | 13.8% |
| Matrices de matchups | 0.47 | 1.1% |
| ML : CV 5 folds × 3 modèles + hold-out | 34.67 | 80.2% |

![Pipeline](benchmark/pipeline_stages.png)

L'entraînement ML représente l'essentiel du temps (15 entraînements en validation croisée + 3 sur le train complet, chacun sur le jeu augmenté par inversion des sièges). Les analyses descriptives tiennent en quelques secondes : à cette volumétrie (≈ 5 000 matchs après agrégation) pandas suffit, Spark n'apporterait que du surcoût. Le vrai volume (21 Go) est absorbé à l'ingestion.

## 3. Machine Learning : prédire le vainqueur avant la partie

Variables connues **avant** le match uniquement : composition des deux decks (différence carte par carte), type d'énergie et archétype, siège, et niveau des joueurs (win-rate lissé calculé sur le train, en leave-one-out pour éviter toute fuite de la cible). Train : 3848 matchs, test : 963 matchs (hold-out stratifié 20 %, jamais vus).

| Modèle | AUC (CV 5 folds) | Accuracy test | F1 test | AUC test | Log-loss test | Entraînement (s) |
|---|---:|---:|---:|---:|---:|---:|
| Régression logistique | 0.609 ± 0.023 | 62.6% | 0.707 | 0.641 | 0.674 | 0.897 |
| **Random Forest** | 0.654 ± 0.029 | 64.1% | 0.682 | 0.675 | 0.646 | 1.622 |
| Gradient Boosting | 0.618 ± 0.014 | 62.1% | 0.664 | 0.643 | 0.670 | 3.833 |
| Baseline : classe majoritaire | — | 55.5% | — | 0.500 | — | — |
| Baseline : le 1er joueur gagne | — | 55.5% | 0.713 | 0.500 | 0.687 | — |

![Accuracy](benchmark/ml_accuracy.png)

<p><img src="benchmark/model_roc.png" width="48%"> <img src="benchmark/model_confusion.png" width="40%"></p>

**Lecture.** Le meilleur modèle (Random Forest) atteint **64.1%** de bonnes prédictions contre 55.5% pour la baseline (toujours prédire « le joueur 0 gagne », qui joue toujours en premier dans cet environnement), soit **+8.6 points**, et une AUC de 0.675. Un match de JCC garde une forte part d'aléa (pioche) : l'objectif réaliste est un avantage net sur les baselines, pas une précision de 90 %. La variable de loin la plus importante est l'écart de niveau entre les joueurs, suivie de quelques cartes dresseur (Enhanced Hammer, Nighttime Mine…).

### Coût de l'inférence (en process)

Chargement du modèle : 0.102 s (19.0 Mo). Prédiction unitaire : p50 **9.68 ms**, p95 13.49 ms.

| Taille du batch | Temps (ms) | Prédictions/s |
|---|---:|---:|
| 10 | 10.7 | 932 |
| 100 | 18.6 | 5391 |
| 1000 | 88.6 | 11289 |

**Optimisation trouvée par le benchmark.** Le Random Forest est entraîné avec `n_jobs=-1` ; servi tel quel, chaque prédiction unitaire démarre un pool de threads : p50 = 37.24 ms. En forçant `n_jobs=1` au chargement dans l'API, on descend à 9.68 ms (**×3.8**). Sur Cloud Run (1 vCPU par instance), le parallélisme se gagne en ajoutant des instances, pas des threads.

## 4. Services HTTP

Générateur de charge asynchrone (`benchmarks/load_test.py`, httpx) en boucle fermée : N clients envoient leur requête suivante dès la réponse reçue. 5 requêtes de chauffe par mesure ; seules les réponses 200 entrent dans les percentiles.

### 4.1 En local (API ML, uvicorn 1 worker)

Mesure de référence sans réseau : elle isole le coût applicatif. L'API Rust n'est pas mesurée en local (toolchain Rust absente de la machine) : elle l'est sur Cloud Run.

Premier appel (cold start si l'instance était à zéro) : `127.0.0.1:8090/health` 10.5 ms

| Service | Endpoint | Concurrence | Req/s | p50 (ms) | p95 (ms) | p99 (ms) | Erreurs |
|---|---:|---:|---:|---:|---:|---:|---:|
| ml (Python) | GET /health | 1 | 720.0 | 1.35 | 1.53 | 2.05 | 0.0% |
| ml (Python) | GET /health | 10 | 513.7 | 7.98 | 14.59 | 560.44 | 0.0% |
| ml (Python) | GET /health | 50 | 482.6 | 73.78 | 270.83 | 473.99 | 0.0% |
| ml (Python) | POST /predict | 1 | 71.9 | 12.55 | 20.34 | 22.67 | 0.0% |
| ml (Python) | POST /predict | 10 | 49.4 | 203.51 | 280.69 | 312.96 | 0.0% |
| ml (Python) | POST /predict | 50 | 49.7 | 935.36 | 2156.14 | 3185.96 | 0.0% |
| ml (Python) | POST /predict/batch (100) | 1 | 37.9 | 24.58 | 36.31 | 44.74 | 0.0% |
| ml (Python) | POST /predict/batch (100) | 10 | 22.3 | 441.63 | 596.13 | 608.16 | 0.0% |
| ml (Python) | POST /predict/batch (100) | 50 | 21.2 | 2076.82 | 3424.81 | 3878.36 | 0.0% |

![4.1 En local (API ML, uvicorn 1 worker)](benchmark/http_local.png)

Effet du correctif `n_jobs=1` sur `POST /predict` :

| Concurrence | Req/s avant | Req/s après | Gain | p95 avant (ms) | p95 après (ms) |
|---|---:|---:|---:|---:|---:|
| 1 | 23.9 | 71.9 | ×3.0 | 52.97 | 20.34 |
| 10 | 26.0 | 49.4 | ×1.9 | 441.96 | 280.69 |
| 50 | 25.3 | 49.7 | ×2.0 | 2774.2 | 2156.14 |

### 4.2 Sur Cloud Run (europe-west1)

Services déployés par `deploy/deploy.ps1` : 1 vCPU par instance, scale-to-zero, 5 instances max. Les latences incluent le réseau client → région GCP (TLS, ~10-30 ms depuis la France). À 50 clients, même `GET /` (qui ne fait rien) se dégrade : la limite vient surtout du client (un portable en Wi-Fi) et des nouvelles instances que Cloud Run démarre, pas du code. L'API ML (CPU-bound, 1 vCPU, concurrence 40 par instance) sature dès 10 clients à ~20 req/s par instance : c'est elle qu'il faudrait faire passer à l'échelle (plus d'instances, `--min-instances 1` pour éviter les cold starts de 1,2 % d'erreurs observés).

Premier appel (cold start si l'instance était à zéro) : `pokeanalytics-ml-k2yp44rsbq-ew.a.run.app/health` 143.5 ms, `pokeanalytics-api-k2yp44rsbq-ew.a.run.app/` 95.6 ms, `pokeanalytics-dashboard-k2yp44rsbq-ew.a.run.app` 87.4 ms

| Service | Endpoint | Concurrence | Req/s | p50 (ms) | p95 (ms) | p99 (ms) | Erreurs |
|---|---:|---:|---:|---:|---:|---:|---:|
| api (Rust) | GET / | 1 | 36.3 | 26.83 | 33.39 | 41.35 | 0.0% |
| api (Rust) | GET / | 10 | 326.6 | 27.1 | 60.42 | 76.47 | 0.0% |
| api (Rust) | GET / | 50 | 118.3 | 263.33 | 1131.02 | 1453.93 | 0.0% |
| api (Rust) | GET /health | 1 | 28.4 | 34.46 | 42.13 | 46.76 | 0.0% |
| api (Rust) | GET /health | 10 | 231.7 | 38.42 | 62.36 | 104.52 | 0.0% |
| api (Rust) | GET /health | 50 | 113.7 | 230.06 | 1243.25 | 1480.76 | 0.0% |
| api (Rust) | GET /analytics | 1 | 27.4 | 34.24 | 46.98 | 78.17 | 0.0% |
| api (Rust) | GET /analytics | 10 | 234.1 | 35.78 | 89.22 | 106.34 | 0.0% |
| api (Rust) | GET /analytics | 50 | 120.4 | 256.22 | 1013.22 | 1459.94 | 0.0% |
| api (Rust) | GET /cards?limit=50 | 1 | 23.2 | 40.96 | 53.61 | 71.63 | 0.0% |
| api (Rust) | GET /cards?limit=50 | 10 | 192.0 | 47.78 | 73.54 | 121.41 | 0.0% |
| api (Rust) | GET /cards?limit=50 | 50 | 123.3 | 226.83 | 1067.61 | 1571.03 | 0.0% |
| api (Rust) | GET /battles?limit=20 | 1 | 25.2 | 37.88 | 50.06 | 72.52 | 0.0% |
| api (Rust) | GET /battles?limit=20 | 10 | 223.3 | 39.96 | 77.04 | 109.92 | 0.0% |
| api (Rust) | GET /battles?limit=20 | 50 | 111.2 | 231.37 | 1246.71 | 1927.04 | 0.0% |
| ml (Python) | GET /health | 1 | 32.7 | 28.65 | 40.47 | 49.64 | 0.0% |
| ml (Python) | GET /health | 10 | 274.9 | 32.35 | 50.37 | 91.84 | 0.0% |
| ml (Python) | GET /health | 50 | 122.1 | 251.7 | 1057.45 | 1653.03 | 0.0% |
| ml (Python) | POST /predict | 1 | 20.6 | 47.59 | 57.15 | 68.28 | 0.0% |
| ml (Python) | POST /predict | 10 | 21.7 | 452.99 | 618.2 | 754.29 | 0.0% |
| ml (Python) | POST /predict | 50 | 16.8 | 1024.53 | 14220.88 | 14697.18 | 1.2% |
| ml (Python) | POST /predict/batch (100) | 1 | 13.3 | 73.35 | 92.07 | 102.24 | 0.0% |
| ml (Python) | POST /predict/batch (100) | 10 | 15.7 | 679.21 | 990.12 | 1034.81 | 0.0% |
| ml (Python) | POST /predict/batch (100) | 50 | 22.1 | 595.01 | 4345.05 | 4429.84 | 0.0% |

![4.2 Sur Cloud Run (europe-west1)](benchmark/http_cloud_run.png)

## 5. Bases de données cloud : Firestore vs BigQuery

Run : **Cloud Run Job pokeanalytics-dbbench**, région europe-west1, 2026-12-17 14:53 UTC. Mêmes données dans chaque base (4811 matchs + 9622 lignes joueur-match), mêmes 7 requêtes métier, 20 répétitions (3 pour les scans Firestore). Chaque réponse est comparée au résultat calculé par pandas : une base rapide mais fausse ne compte pas.

|  | Firestore | BigQuery |
|---|---:|---:|
| Chargement des données | 9.71 s | 4.45 s |
| Réponses exactes | 7/7 | 7/7 |
| Connexion (1er appel) | 2.07 s | 471 ms |

Latence médiane (p50) et coût par requête :

| Requête | Ce que ça teste | Firestore | BigQuery |
|---|---:|---:|---:|
| Q1 · Lecture d'un match par id | accès clé-valeur | 14 ms (1 lect.) | 350 ms (10 Mo) |
| Q2 · Win-rate par type de deck | GROUP BY 1 clé | 121 ms (15 lect.) | 309 ms (10 Mo) |
| Q3 · Matrice archétype vs archétype | GROUP BY 2 clés | 2.09 s (9 622 lect.) | 285 ms (10 Mo) |
| Q4 · Carte X contre type Y | filtre tableau + égalité | 19 ms (2 lect.) | 290 ms (10 Mo) |
| Q5 · Parties finies en ≤ 5 tours | filtre d'intervalle + agrégat | 12 ms (1 lect.) | 276 ms (10 Mo) |
| Q6 · Top 10 joueurs (≥ 20 parties) | GROUP BY + HAVING + tri | 1.99 s (9 622 lect.) | 276 ms (10 Mo) |
| Q7 · Durée moyenne des parties | agrégat sur toute la table | 31 ms (5 lect.) | 271 ms (10 Mo) |

![Bases de données](benchmark/db_latency.png)

Lecture par id (Q1) sous charge, depuis un seul conteneur Cloud Run (1 vCPU) :

| Base | Requêtes simultanées | Req/s | p95 | Erreurs |
|---|---:|---:|---:|---:|
| Firestore | 1 | 110.9 | 11 ms | 0 |
| Firestore | 10 | 820.2 | 15 ms | 0 |
| Firestore | 50 | 539.1 | 115 ms | 0 |
| BigQuery | 1 | 3.6 | 330 ms | 0 |
| BigQuery | 10 | 33.4 | 362 ms | 0 |
| BigQuery | 50 | 64.3 | 1.04 s | 0 |

**Effet de l'emplacement du client.** Les mêmes mesures lancées depuis un portable en France (Wi-Fi) sont nettement plus lentes : c'est la raison pour laquelle le benchmark tourne en Cloud Run Job dans la région des bases.

| Base | Mesure | Depuis le portable | Depuis Cloud Run | Écart |
|---|---:|---:|---:|---:|
| Firestore | Chargement | 72.96 s | 9.71 s | ×7.5 |
| Firestore | Q1 | 65 ms | 14 ms | ×4.5 |
| Firestore | Q3 | 6.41 s | 2.09 s | ×3.1 |
| BigQuery | Chargement | 6.88 s | 4.45 s | ×1.5 |
| BigQuery | Q1 | 739 ms | 350 ms | ×2.1 |
| BigQuery | Q3 | 611 ms | 285 ms | ×2.1 |

**Lecture.**
- **Firestore** est imbattable sur l'accès par clé (Q1 ≈ 14 ms) et les agrégations simples indexées (Q4, Q5), mais il n'a ni GROUP BY ni JOIN : Q3 et Q6 obligent à rapatrier les ~9 600 documents (≈ 2 s, 9 622 lectures facturées à chaque appel). Les agrégations filtrées exigent en plus des **index composites déclarés à l'avance**.
- **BigQuery** a une latence quasi constante (~300 ms) quelle que soit la requête : c'est le coût fixe d'un job. Lent pour une lecture unitaire, mais c'est le seul des trois conçu pour le SQL analytique (GROUP BY / HAVING / JOIN) sur des To, et il charge les données le plus vite (load job Parquet). Chaque requête est facturée 10 Mo minimum.
- **MongoDB Atlas** (pipeline $group côté serveur) : code prêt et validé hors-ligne (mêmes réponses que pandas), mesure cloud en attente du cluster Atlas.

## 6. Conclusions

- **Le volume est à l'ingestion** : 21 Go de JSON → 0,13 Mo de Parquet. C'est l'étape à paralléliser ; au-delà, tout le pipeline analytique + ML tient en moins d'une minute sur un portable.
- **Le ML apporte un gain mesurable** sur les baselines, avec un modèle de 19 Mo servi en ~10 ms par prédiction.
- **Le benchmark a trouvé un vrai problème** (thread-pool scikit-learn par requête) et l'a corrigé : débit ×3 sur `/predict`.
- **Pour monter en charge** : sur Cloud Run, augmenter `--max-instances` (scalabilité horizontale), garder `concurrency` bas pour l'API ML (CPU-bound, GIL) et haut pour l'API Rust (I/O-bound vers Firestore) ; `--min-instances 1` supprime le cold start pour une démo.
- **Le bon outil dépend de la requête** : Firestore pour servir l'application (lecture par id, temps réel), BigQuery pour l'analytique (GROUP BY sur tout l'historique), MongoDB comme compromis. Une architecture réaliste combine Firestore (opérationnel) + BigQuery (analytique), alimenté par l'ingestion.
- **Côté Firestore**, les endpoints `/cards` et `/battles` font une requête par appel : un cache mémoire de quelques secondes dans l'API Rust réduirait la latence et le nombre de lectures facturées.
