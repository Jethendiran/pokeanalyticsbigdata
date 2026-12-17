"""PokéAnalytics ML API — serves the winner-prediction model.

    uvicorn api.main:app --port 8080

Endpoints
  GET  /              service info
  GET  /health        model loaded?
  GET  /model         metrics of the deployed model (CV + hold-out)
  POST /predict       {"deck_0": [60 ids], "deck_1": [60 ids], "player_0": "...", ...}
  GET  /decks         reference decklist of the most played archetypes
  POST /predict/batch {"matches": [ {...}, ... ]}   (max 500)

The model bundle (machine_learning/models/winner_model.joblib) and its metrics
(data/analytics/model_metrics.json) are baked into the container image.
"""
from __future__ import annotations

import json
import os
import time
from functools import lru_cache
from pathlib import Path

import joblib
import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
MODEL_PATH = Path(os.environ.get("POKE_MODEL", ROOT / "machine_learning" / "models" / "winner_model.joblib"))
METRICS_PATH = Path(os.environ.get("POKE_MODEL_METRICS", ROOT / "data" / "analytics" / "model_metrics.json"))
DECKS_PATH = ROOT / "data" / "analytics" / "sample_decks.json"
STARTED = time.time()

app = FastAPI(title="PokéAnalytics ML API", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST"], allow_headers=["*"])


class Match(BaseModel):
    deck_0: list[int] = Field(..., min_length=1, max_length=80)
    deck_1: list[int] = Field(..., min_length=1, max_length=80)
    player_0: str = "?"
    player_1: str = "?"
    first_player: int | None = Field(None, ge=0, le=1)


class Batch(BaseModel):
    matches: list[Match] = Field(..., min_length=1, max_length=500)


@lru_cache(maxsize=1)
def bundle():
    if not MODEL_PATH.exists():
        raise HTTPException(503, f"Modèle absent ({MODEL_PATH.name}) : lance machine_learning.train_model")
    b = joblib.load(MODEL_PATH)
    # The forest is trained with n_jobs=-1; for single-row requests the thread-pool
    # start-up dominates (~37 ms vs ~9 ms). Serve single-threaded, scale with instances.
    if "n_jobs" in b["model"].get_params():
        b["model"].set_params(n_jobs=1)
    return b


@lru_cache(maxsize=1)
def metrics() -> dict:
    return json.loads(METRICS_PATH.read_text(encoding="utf-8")) if METRICS_PATH.exists() else {}


def _predict(matches: list[Match]) -> list[float]:
    b = bundle()
    df = pd.DataFrame([m.model_dump() for m in matches])
    return b["model"].predict_proba(b["features"].transform(df))[:, 1].tolist()


def _result(p: float) -> dict:
    return {"proba_player0_wins": round(p, 4), "predicted_winner": 0 if p >= 0.5 else 1,
            "confidence": round(max(p, 1 - p), 4)}


@app.get("/")
def home():
    m = metrics()
    return {"service": "PokéAnalytics ML API", "model": m.get("best_model"),
            "trained_on": m.get("n_train"), "uptime_s": round(time.time() - STARTED, 1)}


@app.get("/health")
def health():
    bundle()
    return {"status": "healthy", "model_loaded": True}


@app.get("/model")
def model_info():
    m = metrics()
    if not m:
        raise HTTPException(404, "model_metrics.json absent")
    return {k: m[k] for k in ("best_model", "n_matches", "n_train", "n_test", "cv", "holdout", "top_features") if k in m}


@app.get("/decks")
def decks():
    if not DECKS_PATH.exists():
        raise HTTPException(404, "sample_decks.json absent")
    return json.loads(DECKS_PATH.read_text(encoding="utf-8"))


@app.post("/predict")
def predict(match: Match):
    return _result(_predict([match])[0])


@app.post("/predict/batch")
def predict_batch(batch: Batch):
    return {"predictions": [_result(p) for p in _predict(batch.matches)]}


@app.on_event("startup")
def _warmup():
    try:  # load the model at boot so the first request is not slow
        bundle()
    except HTTPException:
        pass
