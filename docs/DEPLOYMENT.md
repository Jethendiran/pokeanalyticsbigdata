# Déploiement — Google Cloud Run

Trois services, construits par Cloud Build et déployés dans `europe-west1` :

| Service Cloud Run | Code | Image | Rôle |
|---|---|---|---|
| `pokeanalytics-api` | `rust_processor/src/bin/api.rs` | `rust_processor/Dockerfile` | API REST (axum) sur Firestore : `/analytics`, `/cards`, `/battles` |
| `pokeanalytics-ml` | `api/main.py` | `deploy/Dockerfile.ml` | Prédiction du vainqueur (FastAPI + scikit-learn) : `/predict`, `/predict/batch`, `/model`, `/decks` |
| `pokeanalytics-dashboard` | `dashboard/app.py` | `deploy/Dockerfile.dashboard` | Streamlit, appelle les deux API (page *Match Predictor* pour le ML) |

Les services tournent sous un compte de service dédié `pokeanalytics-run` qui n'a que le rôle
`roles/datastore.user` (lecture/écriture Firestore). Aucune clé JSON n'est embarquée dans les images.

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

## Benchmarker le déploiement

```powershell
python -m benchmarks.run_benchmark --section http --deployed
python -m benchmarks.make_report    # met à jour docs/BENCHMARK.md
```

## Coût

Scale-to-zero (`--min-instances 0`) : hors usage, rien n'est facturé hormis le stockage des images
(Artifact Registry, ~1 Go). Pour une démo sans cold start, passer temporairement
`--min-instances 1` sur le dashboard et l'API ML.
