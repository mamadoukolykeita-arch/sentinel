"""Entraîne le Random Forest (fraude) et l'Isolation Forest (anomalies).

Deux sources de données possibles :
  1. données simulées (par défaut, aucune dépendance) :
       python train.py
  2. fichier CSV réel avec les colonnes :
       amount,hour,country,new_beneficiary,new_device,tx_last_hour,label
       python train.py --data mes_transactions.csv

Le modèle est compressé et accompagné de ses métriques (voir /api/model).
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import pathlib
import sys

import joblib
import numpy as np
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.metrics import (
    average_precision_score,
    confusion_matrix,
    precision_recall_fscore_support,
    roc_auc_score,
)
from sklearn.model_selection import train_test_split

from app.scoring import FEATURES, PAYS, country_risk, normalize_country, rules_score

rng = np.random.default_rng(42)
DEFAULT_OUT = pathlib.Path(__file__).resolve().parent / "model" / "sentinel.joblib"


def make_simulated_data(n: int = 20000):
    """Génère un jeu de transactions réaliste (montants, heures, pays, vélocité)."""
    rows, y = [], []
    for _ in range(n):
        big = rng.random() < 0.2
        amount = rng.uniform(1.2e6, 9e6) if big else rng.uniform(5e3, 6e5)
        hour = int(rng.integers(0, 6)) if rng.random() < 0.15 else int(rng.integers(6, 24))
        country = PAYS[int(rng.choice(len(PAYS), p=[.5, .12, .1, .1, .08, .1]))]
        new_beneficiary = rng.random() < .3
        new_device = rng.random() < .15
        velocity = int(rng.poisson(1.5 if rng.random() > .1 else 5))
        s, _ = rules_score(amount, hour, country, new_beneficiary, new_device, velocity)
        p = 1 / (1 + np.exp(-(s - 60) / 8))  # probabilité de fraude liée au risque
        y.append(int(rng.random() < p))
        rows.append([
            amount, hour, country_risk(country),
            int(new_beneficiary), int(new_device), velocity,
        ])
    return np.asarray(rows, dtype=float), np.asarray(y, dtype=int)


def _as_bool(value: str) -> int:
    return int(str(value).strip().lower() in {"1", "true", "vrai", "yes", "oui", "y"})


def load_csv_data(path: pathlib.Path):
    """Charge un CSV réel (colonnes de FEATURES + label)."""
    rows, y = [], []
    with path.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        missing = [c for c in FEATURES + ["label"] if c not in (reader.fieldnames or [])]
        if missing:
            raise SystemExit(
                f"Colonnes manquantes dans {path} : {', '.join(missing)}. "
                f"Colonnes attendues : {', '.join(FEATURES + ['label'])}"
            )
        for i, r in enumerate(reader, start=2):
            try:
                rows.append([
                    float(r["amount"]),
                    int(float(r["hour"])),
                    country_risk(normalize_country(r["country"])),
                    _as_bool(r["new_beneficiary"]),
                    _as_bool(r["new_device"]),
                    int(float(r["tx_last_hour"])),
                ])
                y.append(int(float(r["label"])))
            except (ValueError, TypeError) as exc:
                raise SystemExit(f"Ligne {i} invalide : {exc}") from exc
    if not rows:
        raise SystemExit("Le fichier CSV ne contient aucune ligne.")
    return np.asarray(rows, dtype=float), np.asarray(y, dtype=int)


def train(X, y, trees: int, max_depth: int, source: str):
    if len(np.unique(y)) < 2:
        raise SystemExit("Le jeu de données doit contenir les deux classes (label 0 et 1).")
    Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=.25, stratify=y, random_state=1)
    rf = RandomForestClassifier(
        n_estimators=trees,
        max_depth=max_depth,
        min_samples_leaf=2,
        class_weight="balanced",
        random_state=1,
        n_jobs=-1,
    ).fit(Xtr, ytr)
    iso = IsolationForest(
        n_estimators=min(trees, 200), contamination=.05, random_state=1, n_jobs=-1
    ).fit(Xtr)

    proba = rf.predict_proba(Xte)[:, 1]
    pred = (proba >= 0.5).astype(int)
    precision, recall, f1, _ = precision_recall_fscore_support(
        yte, pred, average="binary", zero_division=0
    )
    metrics = {
        "roc_auc": round(float(roc_auc_score(yte, proba)), 4),
        "auc_pr": round(float(average_precision_score(yte, proba)), 4),
        "precision": round(float(precision), 4),
        "recall": round(float(recall), 4),
        "f1": round(float(f1), 4),
        "test_size": int(len(yte)),
        "fraud_rate": round(float(y.mean()), 4),
        "confusion_matrix": confusion_matrix(yte, pred).tolist(),
    }
    params = {
        "trees": trees,
        "max_depth": max_depth,
        "isolation_contamination": 0.05,
        "features": FEATURES,
    }
    return rf, iso, metrics, params


def main(argv=None):
    parser = argparse.ArgumentParser(description="Entraînement du modèle Sentinel")
    parser.add_argument("--data", type=pathlib.Path, help="CSV réel (sinon données simulées)")
    parser.add_argument("--n", type=int, default=20000, help="Taille des données simulées")
    parser.add_argument("--trees", type=int, default=160, help="Nombre d'arbres")
    parser.add_argument("--max-depth", type=int, default=14, help="Profondeur maximale")
    parser.add_argument("--out", type=pathlib.Path, default=DEFAULT_OUT)
    parser.add_argument("--no-compress", action="store_true")
    args = parser.parse_args(argv)

    if args.data:
        print(f"Chargement des données réelles : {args.data}")
        X, y = load_csv_data(args.data)
        source = f"CSV réel : {args.data.name}"
    else:
        print(f"Génération de {args.n} transactions simulées…")
        X, y = make_simulated_data(args.n)
        source = "données simulées"

    rf, iso, metrics, params = train(X, y, args.trees, args.max_depth, source)
    trained_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    version = trained_at.replace("-", "").replace(":", "").replace("+0000", "Z")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(
        {
            "rf": rf,
            "iso": iso,
            "features": FEATURES,
            "version": version,
            "trained_at": trained_at,
            "metrics": metrics,
            "params": params,
            "data_source": source,
        },
        args.out,
        compress=0 if args.no_compress else 3,
    )

    size_mb = args.out.stat().st_size / 1e6
    print("\n— Rapport d'évaluation (seuil 0,50) —")
    print(f"AUC-PR          : {metrics['auc_pr']}")
    print(f"ROC-AUC         : {metrics['roc_auc']}")
    print(f"Précision       : {metrics['precision']}")
    print(f"Rappel          : {metrics['recall']}")
    print(f"F1              : {metrics['f1']}")
    print(f"Matrice de confusion : {metrics['confusion_matrix']}")
    print(f"\nModèle enregistré : {args.out} ({size_mb:.2f} Mo)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
