# PokéAnalytics ML API (FastAPI + scikit-learn) — build context: repo root
FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8080 PYTHONPATH=/app
WORKDIR /app
COPY deploy/requirements-ml.txt .
RUN pip install --no-cache-dir -r requirements-ml.txt
COPY analytics/__init__.py analytics/common.py analytics/
COPY machine_learning/__init__.py machine_learning/train_model.py machine_learning/
COPY machine_learning/models/winner_model.joblib machine_learning/models/
COPY data/analytics/model_metrics.json data/analytics/sample_decks.json data/analytics/
COPY data/processed/card_reference.csv data/processed/
COPY api/ api/
EXPOSE 8080
CMD exec uvicorn api.main:app --host 0.0.0.0 --port ${PORT} --workers 1
