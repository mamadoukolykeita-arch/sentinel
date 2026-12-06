"""Sentinel API — détection des transactions financières suspectes.

Endpoints principaux :
  GET  /api/health           état du service et du modèle
  GET  /api/model            fiche du modèle (version, métriques)
  POST /api/predict          score d'une transaction
  POST /api/predict/batch    score de plusieurs transactions (import CSV)
  GET  /api/transactions     flux de démonstration déjà scoré
  GET  /                     interface web
  GET  /docs                 documentation interactive (Swagger)
"""
from __future__ import annotations

import hashlib
import logging
import os
import pathlib
import random
import time
import uuid
from contextlib import asynccontextmanager

import joblib
import numpy as np
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from .scoring import (
    ANOMALY_BONUS,
    FEATURES,
    ML_WEIGHT,
    PAYS,
    RULES_WEIGHT,
    advice,
    country_risk,
    decision,
    level,
    normalize_country,
    rules_breakdown,
)

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
log = logging.getLogger("sentinel")

ROOT = pathlib.Path(__file__).resolve().parent.parent
MODEL_PATH = pathlib.Path(os.getenv("MODEL_PATH", ROOT / "model" / "sentinel.joblib"))
STARTED_AT = time.time()


def _load_bundle():
    if not MODEL_PATH.exists():
        raise RuntimeError(
            f"Modèle introuvable : {MODEL_PATH}. Lancez `python train.py` avant de démarrer l'API."
        )
    bundle = joblib.load(MODEL_PATH)
    if "rf" not in bundle or "iso" not in bundle:
        raise RuntimeError("Modèle invalide : clés 'rf' et 'iso' attendues.")
    digest = hashlib.sha256(MODEL_PATH.read_bytes()).hexdigest()[:12]
    meta = {
        "model_version": bundle.get("version", digest),
        "trained_at": bundle.get("trained_at"),
        "metrics": bundle.get("metrics", {}),
        "params": bundle.get("params", {}),
        "data_source": bundle.get("data_source", "données simulées"),
        "features": bundle.get("features", FEATURES),
        "size_mb": round(MODEL_PATH.stat().st_size / 1e6, 2),
        "sha256_12": digest,
    }
    return bundle["rf"], bundle["iso"], meta


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info(
        "Sentinel démarré - modèle %s (%.2f Mo)",
        MODEL_META["model_version"],
        MODEL_META["size_mb"],
    )
    yield


app = FastAPI(
    title="Sentinel API",
    version="1.1",
    description=(
        "Détection des transactions financières suspectes : score 0-100 explicable "
        "(règles métier + Random Forest + Isolation Forest)."
    ),
    lifespan=lifespan,
)

_origins = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "*").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)
app.add_middleware(GZipMiddleware, minimum_size=1000)


@app.middleware("http")
async def observability(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
    t0 = time.perf_counter()
    response = await call_next(request)
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Response-Time-Ms"] = str(elapsed_ms)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    log.info("%s %s -> %s (%sms, %s)", request.method, request.url.path,
             response.status_code, elapsed_ms, request_id)
    return response


RF, ISO, MODEL_META = _load_bundle()


class Tx(BaseModel):
    amount: float = Field(ge=0, le=1e10, description="Montant en FCFA")
    hour: int = Field(ge=0, le=23, description="Heure locale de la transaction")
    country: str = Field(default="Mali", description="Pays de destination (nom ou code ISO)")
    new_beneficiary: bool = Field(default=False, description="Premier virement vers ce bénéficiaire")
    new_device: bool = Field(default=False, description="Premier usage de cet appareil")
    tx_last_hour: int = Field(default=0, ge=0, le=500, description="Transactions du client sur 60 min")
    transaction_id: str | None = Field(default=None, max_length=100)
    client: str | None = Field(default=None, max_length=120)

    @field_validator("country")
    @classmethod
    def _valid_country(cls, value: str) -> str:
        return normalize_country(value)


class BatchIn(BaseModel):
    transactions: list[Tx] = Field(min_length=1, max_length=5000)


def _score_one(t: Tx, rs: int, factors: list[tuple[str, int]], proba: float, anomaly: bool) -> dict:
    ml_points = round(proba * 100 * ML_WEIGHT, 1)
    rules_points = round(rs * RULES_WEIGHT, 1)
    bonus = ANOMALY_BONUS if anomaly else 0.0
    score = round(min(rules_points + ml_points + bonus, 100.0), 1)
    reasons = [f"{label} (+{points})" for label, points in factors]
    if anomaly:
        reasons.append(f"Profil atypique détecté par l’Isolation Forest (+{int(ANOMALY_BONUS)})")
    factors_out = [{"label": label, "points": points} for label, points in factors]
    if anomaly:
        factors_out.append({"label": "Profil atypique (Isolation Forest)", "points": int(ANOMALY_BONUS)})
    lvl = level(score)
    return {
        "transaction_id": t.transaction_id,
        "client": t.client,
        "amount": t.amount,
        "hour": t.hour,
        "country": t.country,
        "new_beneficiary": t.new_beneficiary,
        "new_device": t.new_device,
        "tx_last_hour": t.tx_last_hour,
        "score": score,
        "level": lvl,
        "decision": decision(lvl),
        "rules_score": rs,
        "ml_probability": round(proba, 4),
        "anomaly": anomaly,
        "reasons": reasons,
        "factors": factors_out,
        "breakdown": {
            "rules": rules_points,
            "ml": ml_points,
            "anomaly": bonus,
        },
        "recommendation": advice(lvl),
    }


def analyse_many(items: list[Tx]) -> list[dict]:
    if not items:
        return []
    X = np.array(
        [
            [
                t.amount,
                t.hour,
                country_risk(t.country),
                int(t.new_beneficiary),
                int(t.new_device),
                t.tx_last_hour,
            ]
            for t in items
        ],
        dtype=float,
    )
    probas = RF.predict_proba(X)[:, 1]
    anomalies = ISO.predict(X) == -1
    out = []
    for t, proba, anomaly in zip(items, probas, anomalies):
        factors, rs = rules_breakdown(
            t.amount, t.hour, t.country, t.new_beneficiary, t.new_device, t.tx_last_hour
        )
        out.append(_score_one(t, rs, factors, float(proba), bool(anomaly)))
    return out


@app.get("/api/health", tags=["système"])
def health():
    return {
        "status": "ok",
        "model": "RandomForest + IsolationForest",
        "model_version": MODEL_META["model_version"],
        "uptime_s": round(time.time() - STARTED_AT, 1),
        "docs": "/docs",
    }


@app.get("/api/model", tags=["système"])
def model_card():
    return {
        "name": "Sentinel — détection de fraude",
        "version": MODEL_META["model_version"],
        "trained_at": MODEL_META["trained_at"],
        "data_source": MODEL_META["data_source"],
        "features": MODEL_META["features"],
        "metrics": MODEL_META["metrics"],
        "params": MODEL_META["params"],
        "weights": {"rules": RULES_WEIGHT, "ml": ML_WEIGHT, "anomaly_bonus": ANOMALY_BONUS},
        "countries": PAYS,
        "model_size_mb": MODEL_META["size_mb"],
        "sha256_12": MODEL_META["sha256_12"],
    }


@app.post("/api/predict", tags=["prédiction"])
@app.post("/api/v1/predict", include_in_schema=False)
def predict(t: Tx):
    return analyse_many([t])[0]


@app.post("/api/predict/batch", tags=["prédiction"])
@app.post("/api/v1/predict/batch", include_in_schema=False)
def predict_batch(batch: BatchIn):
    t0 = time.perf_counter()
    results = analyse_many(batch.transactions)
    scores = [r["score"] for r in results]
    return {
        "count": len(results),
        "summary": {
            "count": len(results),
            "average_score": round(sum(scores) / len(scores), 1),
            "alerts": sum(1 for r in results if r["level"] != "Normale"),
            "critical": sum(1 for r in results if r["level"] == "Critique"),
            "max_score": max(scores),
        },
        "processing_ms": round((time.perf_counter() - t0) * 1000, 1),
        "results": results,
    }


@app.get("/api/transactions", tags=["démonstration"])
def transactions(n: int = Query(default=60, ge=1, le=500), seed: int = Query(default=7, ge=0)):
    r = random.Random(seed)
    noms = [
        "Aminata Diarra", "Moussa Keïta", "Fatoumata Sow", "Ibrahim Coulibaly",
        "Awa Traoré", "Seydou Camara", "Mariam Sidibé", "Oumar Bah",
        "Kadiatou Maïga", "Boubacar Diallo",
    ]
    items = []
    for i in range(n):
        big = r.random() < 0.25
        items.append(
            Tx(
                transaction_id=f"TX-{1001 + i}",
                client=r.choice(noms),
                amount=round((r.uniform(1.5e6, 8e6) if big else r.uniform(5e3, 4e5)) / 500) * 500,
                hour=r.randint(0, 5) if r.random() < 0.2 else r.randint(6, 23),
                country=r.choice(PAYS),
                new_beneficiary=r.random() < 0.3,
                new_device=r.random() < 0.15,
                tx_last_hour=r.randint(0, 5),
            )
        )
    return analyse_many(items)


@app.get("/api/favicon.ico", include_in_schema=False)
def favicon():
    return JSONResponse(status_code=204, content=None)


app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


@app.get("/", include_in_schema=False)
def home():
    index = ROOT / "static" / "index.html"
    if not index.exists():
        raise HTTPException(status_code=404, detail="Interface introuvable")
    return FileResponse(index, headers={"Cache-Control": "no-cache"})
