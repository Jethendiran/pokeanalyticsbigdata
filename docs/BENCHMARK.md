# Benchmark — PokéAnalytics

Mesures produites par `python -m benchmarks.run_benchmark` puis mises en forme par `python -m benchmarks.make_report`. Les chiffres bruts sont dans [`benchmarks/results/results.json`](../benchmarks/results/results.json).

## Environnement de mesure

|  | Valeur |
|---|---:|
| CPU | Intel(R) Core(TM) i5-9300H CPU @ 2.40GHz |
| Cœurs (physiques / logiques) | 4 / 8 |
| RAM | 11.9 Go |
| OS | Windows-10-10.0.26200-SP0 |
| Python | 3.11.9 |
| Date | 2026-12-17T00:41:21+00:00 |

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

### 4.2 Sur Cloud Run

> À compléter après déploiement : `.\deploy\deploy.ps1` puis `python -m benchmarks.run_benchmark --section http --deployed` et `python -m benchmarks.make_report`.

## 5. Conclusions

- **Le volume est à l'ingestion** : 21 Go de JSON → 0,13 Mo de Parquet. C'est l'étape à paralléliser ; au-delà, tout le pipeline analytique + ML tient en moins d'une minute sur un portable.
- **Le ML apporte un gain mesurable** sur les baselines, avec un modèle de 19 Mo servi en ~10 ms par prédiction.
- **Le benchmark a trouvé un vrai problème** (thread-pool scikit-learn par requête) et l'a corrigé : débit ×3 sur `/predict`.
- **Pour monter en charge** : sur Cloud Run, augmenter `--max-instances` (scalabilité horizontale), garder `concurrency` bas pour l'API ML (CPU-bound, GIL) et haut pour l'API Rust (I/O-bound vers Firestore) ; `--min-instances 1` supprime le cold start pour une démo.
- **Côté Firestore**, les endpoints `/cards` et `/battles` font une requête par appel : un cache mémoire de quelques secondes dans l'API Rust réduirait la latence et le nombre de lectures facturées.
