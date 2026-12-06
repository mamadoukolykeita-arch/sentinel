"""Sentinel — moteur de détection de fraude (règles + Random Forest + Isolation Forest).

Ce module isole le chargement du modèle et le scoring vectorisé pour être utilisé
à la fois par l'API et par l'import CSV / les données de démonstration.
"""
from __future__ import annotations

import hashlib
import os
import pathlib

import joblib
import numpy as np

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

ROOT = pathlib.Path(__file__).resolve().parent.parent
MODEL_PATH = pathlib.Path(os.getenv("MODEL_PATH", ROOT / "model" / "sentinel.joblib"))


def load_bundle():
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


RF, ISO, MODEL_META = load_bundle()


def _score_one(t: dict, rs: int, factors: list[tuple[str, int]], proba: float, anomaly: bool) -> dict:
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
        "transaction_id": t.get("transaction_id"),
        "client": t.get("client"),
        "amount": float(t.get("amount") or 0),
        "hour": int(t.get("hour") if t.get("hour") is not None else 12),
        "country": t.get("country") or "Mali",
        "new_beneficiary": bool(t.get("new_beneficiary")),
        "new_device": bool(t.get("new_device")),
        "tx_last_hour": int(t.get("tx_last_hour") or 0),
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


def analyse_many(items: list[dict]) -> list[dict]:
    """Score une liste de transactions (dicts). Conserve l'ordre d'entrée."""
    if not items:
        return []
    normalized = []
    for t in items:
        try:
            country = normalize_country(str(t.get("country") or "Mali"))
        except ValueError:
            country = str(t.get("country") or "Mali")
        normalized.append({**t, "country": country})
    X = np.array(
        [
            [
                float(t.get("amount") or 0),
                int(t.get("hour") if t.get("hour") is not None else 12),
                country_risk(t["country"]),
                int(bool(t.get("new_beneficiary"))),
                int(bool(t.get("new_device"))),
                int(t.get("tx_last_hour") or 0),
            ]
            for t in normalized
        ],
        dtype=float,
    )
    probas = RF.predict_proba(X)[:, 1]
    anomalies = ISO.predict(X) == -1
    out = []
    for t, proba, anomaly in zip(normalized, probas, anomalies):
        factors, rs = rules_breakdown(
            t.get("amount") or 0,
            t.get("hour") if t.get("hour") is not None else 12,
            t["country"],
            t.get("new_beneficiary"),
            t.get("new_device"),
            t.get("tx_last_hour") or 0,
        )
        out.append(_score_one(t, rs, factors, float(proba), bool(anomaly)))
    return out


def score_one(item: dict) -> dict:
    return analyse_many([item])[0]


__all__ = [
    "ANOMALY_BONUS",
    "FEATURES",
    "ISO",
    "ML_WEIGHT",
    "MODEL_META",
    "MODEL_PATH",
    "PAYS",
    "RF",
    "RULES_WEIGHT",
    "analyse_many",
    "load_bundle",
    "score_one",
]
