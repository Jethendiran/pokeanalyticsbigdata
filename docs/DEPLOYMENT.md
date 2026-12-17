# Déploiement — Google Cloud Run

Trois services, construits par Cloud Build et déployés dans `europe-west1` :

| Service Cloud Run | Code | Image | Rôle |
|---|---|---|---|
| `pokeanalytics-api` | `rust_processor/src/bin/api.rs` | `rust_processor/Dockerfile` | API REST (axum) sur Firestore : `/analytics`, `/cards`, `/battles` |
| `pokeanalytics-ml` | `api/main.py` | `deploy/Dockerfile.ml` | Prédiction du vainqueur (FastAPI + scikit-learn) : `/predict`, `/predict/batch`, `/model`, `/decks` |
| `pokeanalytics-dashboard` | `dashboard/app.py` | `deploy/Dockerfile.dashboard` | Streamlit : appelle les deux API (page *Match Predictor*) et affiche le benchmark des bases (page *DB Benchmark*) |
| `pokeanalytics-dbbench` (Cloud Run **Job**) | `db_benchmark/` | `deploy/Dockerfile.dbbench` | Benchmark Firestore vs MongoDB Atlas vs BigQuery, résultats publiés dans Firestore `bench_results/latest` |

Les services tournent sous un compte de service dédié `pokeanalytics-run` qui n'a que les rôles
`roles/datastore.user` (Firestore), `roles/bigquery.dataEditor` + `roles/bigquery.jobUser` (BigQuery)
et l'accès au secret `mongodb-uri` (Secret Manager). Aucune clé ni mot de passe n'est embarqué dans les images.

## Prérequis (une fois)

1. Installer le SDK : `winget install Google.CloudSDK` (ou https://cloud.google.com/sdk/docs/install)
2. `gcloud auth login` avec un compte propriétaire/éditeur du projet `pokeanalytics-bigdata`
3. Avoir entraîné le modèle (il est copié dans l'image ML) :

```powershell
python ingestion/download_data.py            # ou laisser le dataset dans le cache kagglehub
python -m processing.build_battle_dataset    # 21 Go de JSON -> data/processed/matches.parquet
python -m analytics.run_all                  # analyses + modèle
```

## Déployer

```powershell
.\deploy\deploy.ps1                 # build (Cloud Build) + déploiement des 3 services
.\deploy\deploy.ps1 -SkipBuild      # redéployer les images existantes
```

Le script écrit les URLs dans `deploy/urls.json`.

## MongoDB Atlas (une fois)

1. cloud.mongodb.com → cluster **M0 gratuit**, fournisseur **Google Cloud**, région **Belgium (europe-west1)**.
2. *Database Access* : créer un utilisateur. *Network Access* : `0.0.0.0/0` (Cloud Run n'a pas d'IP fixe).
3. Dans `.env` à la racine (ignoré par git) : `MONGODB_URI=mongodb+srv://<user>:<mdp>@<cluster>.mongodb.net`

`deploy.ps1` copie cette valeur dans Secret Manager ; sans elle, le benchmark tourne sur Firestore + BigQuery.

## Benchmark des bases de données

```powershell
.\deploy\run_db_benchmark.ps1            # exécute le Cloud Run Job (données déjà chargées)
.\deploy\run_db_benchmark.ps1 -Reload    # recharge les 3 bases et chronomètre le chargement
```

Résultats : page **DB Benchmark** du dashboard (graphiques + « course en direct »).
En local : `python -m db_benchmark.run` (nécessite `gcloud auth application-default login`).

Index composites Firestore nécessaires (créés une fois) :

```powershell
gcloud firestore indexes composite create --collection-group=bench_player_matches --field-config=field-path=deck_type,order=ascending --field-config=field-path=won,order=ascending
gcloud firestore indexes composite create --collection-group=bench_player_matches --field-config=field-path=deck_cards,array-config=contains --field-config=field-path=opp_deck_type,order=ascending --field-config=field-path=won,order=ascending
gcloud firestore indexes composite create --collection-group=bench_player_matches --field-config=field-path=n_turns,order=ascending --field-config=field-path=won,order=ascending
```

## Benchmarker le déploiement (HTTP)

```powershell
python -m benchmarks.run_benchmark --section http --deployed
python -m benchmarks.make_report    # met à jour docs/BENCHMARK.md
```

## Coût

Scale-to-zero (`--min-instances 0`) : hors usage, rien n'est facturé hormis le stockage des images
(Artifact Registry, ~1 Go). Pour une démo sans cold start, passer temporairement
`--min-instances 1` sur le dashboard et l'API ML.
