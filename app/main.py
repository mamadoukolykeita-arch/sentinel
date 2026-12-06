"""Sentinel API — détection de fraude + gestion clients.

Détection de fraude (conservée et enrichie) :
  GET  /api/health              état du service et du modèle
  GET  /api/model               fiche du modèle (version, métriques)
  POST /api/predict             score d'une transaction
  POST /api/predict/batch       score de plusieurs transactions (lot / CSV)
  GET  /api/transactions        flux de démonstration déjà scoré

Gestion clients (base SQLite) :
  GET/POST         /api/clients
  GET/PUT/DELETE   /api/clients/{id}          fiche + profil de risque
  POST             /api/clients/{id}/transactions
  POST             /api/clients/{id}/realisations
  GET              /api/ledger                transactions enregistrées
  GET              /api/dashboard             agrégats du tableau de bord
  POST             /api/import                import CSV (clients/transactions/réalisations)
  GET              /api/imports               historique des imports
  GET              /api/export/*.csv          exports
  GET  /                        interface web
  GET  /docs                    documentation interactive (Swagger)
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import logging
import os
import pathlib
import random
import time
import uuid
import zipfile
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import db, engine, importer
from .geo import REGION_NAMES, clean_region
from .scoring import (
    ANOMALY_BONUS,
    FEATURES,
    ML_WEIGHT,
    RULES_WEIGHT,
    normalize_country,
)

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
log = logging.getLogger("sentinel")

ROOT = pathlib.Path(__file__).resolve().parent.parent
STARTED_AT = time.time()
MODEL_META = engine.MODEL_META


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    # Par défaut la base démarre VIDE (tous les compteurs à 0).
    # Le jeu de démonstration n'est chargé que si SEED_DEMO=1 est demandé explicitement.
    if os.getenv("SEED_DEMO", "0").lower() in {"1", "true", "yes"}:
        try:
            with db.connect() as conn:
                stats = db.seed_demo(conn, score_fn=engine.score_one)
            if not stats.get("skipped"):
                log.info(
                    "Données de démonstration : %s clients, %s transactions, %s réalisations",
                    stats["created"], stats["transactions"], stats["realisations"],
                )
        except Exception:
            log.exception("Impossible de créer les données de démonstration")
    with db.connect() as conn:
        clients = db.count_clients(conn)
    log.info(
        "Sentinel démarré - modèle %s (%.2f Mo), %s clients",
        MODEL_META["model_version"], MODEL_META["size_mb"], clients,
    )
    yield


app = FastAPI(
    title="Sentinel API",
    version="2.0",
    description=(
        "Détection des transactions financières suspectes et gestion des clients : "
        "score 0-100 explicable (règles métier + Random Forest + Isolation Forest), "
        "revenus, dépenses, réalisations et import CSV intelligent."
    ),
    lifespan=lifespan,
)

_origins = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "*").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)
app.add_middleware(GZipMiddleware, minimum_size=1000)

# La base est prête même si le serveur est lancé sans cycle de vie (tests, scripts).
db.init_db()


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


# ------------------------------------------------------------------------ schémas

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


class ClientIn(BaseModel):
    external_id: str | None = Field(default=None, max_length=100)
    first_name: str = Field(default="", max_length=80)
    last_name: str = Field(default="", max_length=80)
    position: str = Field(default="", max_length=120)
    company: str = Field(default="", max_length=160)
    salary: float = Field(default=0, ge=0, le=1e12)
    phone: str = Field(default="", max_length=40)
    email: str = Field(default="", max_length=160)
    region: str = Field(default="Bamako", max_length=80)
    country: str = Field(default="Mali", max_length=80)
    city: str = Field(default="", max_length=80)
    hired_at: str | None = None
    notes: str = Field(default="", max_length=2000)


class ClientPatch(BaseModel):
    external_id: str | None = Field(default=None, max_length=100)
    first_name: str | None = Field(default=None, max_length=80)
    last_name: str | None = Field(default=None, max_length=80)
    position: str | None = Field(default=None, max_length=120)
    company: str | None = Field(default=None, max_length=160)
    salary: float | None = Field(default=None, ge=0, le=1e12)
    phone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=160)
    region: str | None = Field(default=None, max_length=80)
    country: str | None = Field(default=None, max_length=80)
    city: str | None = Field(default=None, max_length=80)
    hired_at: str | None = None
    notes: str | None = Field(default=None, max_length=2000)


class TransactionIn(BaseModel):
    amount: float = Field(ge=0, le=1e12)
    direction: str = Field(default="out", description="in (revenu) ou out (dépense)")
    hour: int | None = Field(default=None, ge=0, le=23)
    region: str = Field(default="Bamako", max_length=80)
    country: str = Field(default="Mali")
    category: str = Field(default="", max_length=80)
    description: str = Field(default="", max_length=300)
    occurred_at: str | None = None
    new_beneficiary: bool = False
    new_device: bool = False
    tx_last_hour: int = Field(default=0, ge=0, le=500)
    external_id: str | None = Field(default=None, max_length=100)


class RealisationIn(BaseModel):
    label: str = Field(min_length=1, max_length=160)
    category: str = Field(default="", max_length=80)
    amount: float = Field(default=0, ge=0, le=1e12)
    status: str = Field(default="realise", max_length=20)
    achieved_at: str | None = None
    notes: str = Field(default="", max_length=1000)
    external_id: str | None = Field(default=None, max_length=100)


class DecisionIn(BaseModel):
    decision: str = Field(pattern="^(allow|review|block)$")


class ImportIn(BaseModel):
    content: str = Field(min_length=1)
    filename: str = Field(default="import.csv", max_length=200)
    kind: str = Field(default="auto", pattern="^(auto|clients|transactions|realisations)$")
    dry_run: bool = False


# ---------------------------------------------------------------------- helpers

def _client_or_404(conn, client_id: int) -> dict:
    client = db.get_client(conn, client_id)
    if not client:
        raise HTTPException(status_code=404, detail="Client introuvable.")
    return client


def _normalise_hour(payload: dict) -> tuple[str, int]:
    raw = payload.get("occurred_at")
    occurred_at = None
    parsed_hour = None
    if raw:
        occurred_at, parsed_hour = importer.parse_datetime(raw)
        if not occurred_at:
            raise HTTPException(status_code=422, detail=f"Date invalide : {raw!r} (format AAAA-MM-JJ ou JJ/MM/AAAA).")
    if not occurred_at:
        occurred_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    hour = payload.get("hour")
    if hour is None:
        hour = parsed_hour if parsed_hour is not None else 12
    return occurred_at, max(0, min(23, int(hour)))


def _score_transaction_payload(payload: dict) -> tuple[dict, dict]:
    occurred_at, hour = _normalise_hour(payload)
    # L'application est limitée au Mali : la région est conservée pour l'affichage,
    # le modèle de fraude reçoit toujours « Mali » (pas de risque pays étranger).
    region = clean_region(payload.get("region") or payload.get("country") or "Bamako")
    tx = {
        "external_id": payload.get("external_id") or None,
        "occurred_at": occurred_at,
        "amount": abs(float(payload.get("amount") or 0)),
        "direction": "in" if str(payload.get("direction") or "out").lower() in
        ("in", "entree", "entrée", "credit", "crédit") else "out",
        "category": str(payload.get("category") or "").strip(),
        "description": str(payload.get("description") or "").strip(),
        "country": "Mali",
        "region": region,
        "hour": hour,
        "new_beneficiary": bool(payload.get("new_beneficiary")),
        "new_device": bool(payload.get("new_device")),
        "tx_last_hour": int(payload.get("tx_last_hour") or 0),
    }
    scored = engine.score_one({**tx, "country": "Mali"})
    scored["region"] = region
    return tx, scored


def _csv_response(filename: str, headers: list[str], data: list[list]) -> Response:
    buffer = io.StringIO()
    buffer.write("\ufeff")
    writer = csv.writer(buffer, delimiter=";", lineterminator="\n")
    writer.writerow(headers)
    writer.writerows(data)
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _clients_csv(conn) -> tuple[list[str], list[list]]:
    clients = db.client_overview(conn, limit=5000)
    headers = [
        "id", "external_id", "prenom", "nom", "poste", "entreprise", "salaire", "telephone",
        "email", "region", "ville", "date_embauche", "notes", "source", "transactions",
        "risque", "niveau",
    ]
    data = [
        [
            c["id"], c.get("external_id") or "", c["first_name"], c["last_name"], c["position"],
            c["company"], c["salary"], c["phone"], c["email"], c.get("region") or "Bamako",
            c["city"], c.get("hired_at") or "", c["notes"], c.get("source") or "",
            c["tx_count"], c["risk_score"], c["level"],
        ]
        for c in clients
    ]
    return headers, data


def _transactions_csv(conn) -> tuple[list[str], list[list]]:
    txs = db.list_transactions(conn, limit=5000)
    headers = [
        "id", "date", "client", "entreprise", "montant", "sens", "categorie", "description",
        "region", "score", "niveau", "decision", "probabilite_ml", "anomalie",
    ]
    data = [
        [
            t["id"], t["occurred_at"], t["client_name"], t["client_company"] or "", t["amount"],
            "entree" if t["direction"] == "in" else "sortie", t["category"], t["description"],
            t.get("region") or "Bamako", t["score"], t["level"], t["decision"],
            t.get("ml_probability") if t.get("ml_probability") is not None else "",
            "oui" if t["anomaly"] else "non",
        ]
        for t in txs
    ]
    return headers, data


def _realisations_csv(conn) -> tuple[list[str], list[list]]:
    items = db.list_realisations(conn)
    headers = ["id", "date", "client", "realisation", "categorie", "montant", "statut", "notes"]
    data = [
        [r["id"], r.get("achieved_at") or "", r["client_name"], r["label"], r["category"],
         r["amount"], r["status"], r["notes"]]
        for r in items
    ]
    return headers, data


# --------------------------------------------------------------------- système

@app.get("/api/health", tags=["système"])
def health():
    counts = {"clients": 0, "transactions": 0}
    try:
        with db.connect() as conn:
            counts["clients"] = db.count_clients(conn)
            counts["transactions"] = int(
                conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
            )
    except Exception:
        pass
    return {
        "status": "ok",
        "model": "RandomForest + IsolationForest",
        "model_version": MODEL_META["model_version"],
        "uptime_s": round(time.time() - STARTED_AT, 1),
        "database": counts,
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
        "countries": ["Mali"],
        "regions": REGION_NAMES,
        "model_size_mb": MODEL_META["size_mb"],
        "sha256_12": MODEL_META["sha256_12"],
    }


@app.get("/api/regions", tags=["système"])
def regions():
    """Les 19 régions du Mali + le district de Bamako."""
    from .geo import region_options

    return {"count": len(REGION_NAMES), "regions": region_options()}


# ------------------------------------------------------------------- prédiction

@app.post("/api/predict", tags=["prédiction"])
@app.post("/api/v1/predict", include_in_schema=False)
def predict(t: Tx):
    return engine.analyse_many([t.model_dump()])[0]


@app.post("/api/predict/batch", tags=["prédiction"])
@app.post("/api/v1/predict/batch", include_in_schema=False)
def predict_batch(batch: BatchIn):
    t0 = time.perf_counter()
    results = engine.analyse_many([t.model_dump() for t in batch.transactions])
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
            {
                "transaction_id": f"TX-{1001 + i}",
                "client": r.choice(noms),
                "amount": round((r.uniform(1.5e6, 8e6) if big else r.uniform(5e3, 4e5)) / 500) * 500,
                "hour": r.randint(0, 5) if r.random() < 0.2 else r.randint(6, 23),
                "country": "Mali",
                "region": r.choice(REGION_NAMES),
                "new_beneficiary": r.random() < 0.3,
                "new_device": r.random() < 0.15,
                "tx_last_hour": r.randint(0, 5),
            }
        )
    return engine.analyse_many(items)


# ---------------------------------------------------------------------- clients

@app.get("/api/clients", tags=["clients"])
def clients_list(q: str = "", limit: int = Query(default=500, ge=1, le=5000)):
    with db.connect() as conn:
        items = db.client_overview(conn, query=q, limit=limit)
    return {"count": len(items), "clients": items}


@app.post("/api/clients", tags=["clients"], status_code=201)
def client_create(body: ClientIn):
    data = body.model_dump()
    if not (data["first_name"].strip() or data["last_name"].strip()):
        raise HTTPException(status_code=422, detail="Le prénom ou le nom est obligatoire.")
    with db.connect() as conn:
        existing = conn.execute(
            """SELECT id FROM clients WHERE
               (external_id IS NOT NULL AND external_id = ? AND external_id <> '') OR
               (phone_norm <> '' AND phone_norm = ?) OR
               (email <> '' AND lower(email) = lower(?))""",
            (
                data.get("external_id") or "",
                db.phone_key(data.get("phone")),
                data.get("email") or "",
            ),
        ).fetchone()
        if existing:
            raise HTTPException(
                status_code=409,
                detail="Un client avec ce matricule, ce téléphone ou cet e-mail existe déjà.",
            )
        client_id = db.create_client(conn, data)
        bundle = db.client_bundle(conn, client_id)
    return bundle


@app.get("/api/clients/{client_id}", tags=["clients"])
def client_detail(client_id: int, tx_limit: int = Query(default=200, ge=1, le=2000)):
    with db.connect() as conn:
        bundle = db.client_bundle(conn, client_id, tx_limit=tx_limit)
    if not bundle:
        raise HTTPException(status_code=404, detail="Client introuvable.")
    return bundle


@app.put("/api/clients/{client_id}", tags=["clients"])
def client_update(client_id: int, body: ClientPatch):
    data = body.model_dump(exclude_unset=True, exclude_none=True)
    if "first_name" in data or "last_name" in data:
        with db.connect() as conn:
            current = _client_or_404(conn, client_id)
        first = data.get("first_name", current["first_name"])
        last = data.get("last_name", current["last_name"])
        if not (str(first).strip() or str(last).strip()):
            raise HTTPException(status_code=422, detail="Le prénom ou le nom est obligatoire.")
    with db.connect() as conn:
        _client_or_404(conn, client_id)
        if data:
            db.update_client(conn, client_id, data)
        return db.client_bundle(conn, client_id)


@app.delete("/api/clients/{client_id}", tags=["clients"])
def client_delete(client_id: int):
    with db.connect() as conn:
        _client_or_404(conn, client_id)
        db.delete_client(conn, client_id)
    return {"deleted": True, "id": client_id}


@app.post("/api/clients/{client_id}/transactions", tags=["clients"], status_code=201)
def client_add_transaction(client_id: int, body: TransactionIn):
    with db.connect() as conn:
        _client_or_404(conn, client_id)
        tx, scored = _score_transaction_payload(body.model_dump())
        tx_id, created = db.add_transaction(conn, client_id, tx, scored)
        bundle = db.client_bundle(conn, client_id)
    if not created:
        return {
            "created": False,
            "message": "Transaction identique déjà enregistrée (doublon ignoré).",
            "profile": bundle["profile"],
        }
    return {
        "created": True,
        "transaction": {**tx, **scored, "id": tx_id, "client_id": client_id},
        "profile": bundle["profile"],
    }


@app.post("/api/clients/{client_id}/realisations", tags=["clients"], status_code=201)
def client_add_realisation(client_id: int, body: RealisationIn):
    achieved_at = None
    if body.achieved_at:
        achieved_at, _ = importer.parse_datetime(body.achieved_at)
        if not achieved_at:
            raise HTTPException(status_code=422, detail="Date de réalisation invalide.")
    with db.connect() as conn:
        _client_or_404(conn, client_id)
        realisation_id, created = db.add_realisation(conn, client_id, {**body.model_dump(), "achieved_at": achieved_at})
        bundle = db.client_bundle(conn, client_id)
    if not created:
        return {
            "created": False,
            "message": "Réalisation identique déjà enregistrée.",
            "profile": bundle["profile"],
        }
    return {
        "created": True,
        "realisation": {"id": realisation_id, **body.model_dump(), "achieved_at": achieved_at, "client_id": client_id},
        "profile": bundle["profile"],
    }


@app.delete("/api/transactions/{tx_id}", tags=["transactions"])
def transaction_delete(tx_id: int):
    with db.connect() as conn:
        if not db.delete_transaction(conn, tx_id):
            raise HTTPException(status_code=404, detail="Transaction introuvable.")
    return {"deleted": True, "id": tx_id}


@app.post("/api/transactions/{tx_id}/decision", tags=["transactions"])
def transaction_decision(tx_id: int, body: DecisionIn):
    with db.connect() as conn:
        if not db.set_transaction_decision(conn, tx_id, body.decision):
            raise HTTPException(status_code=404, detail="Transaction introuvable.")
        tx = db.get_transaction(conn, tx_id)
    return {"updated": True, "transaction": tx}


@app.delete("/api/realisations/{realisation_id}", tags=["transactions"])
def realisation_delete(realisation_id: int):
    with db.connect() as conn:
        if not db.delete_realisation(conn, realisation_id):
            raise HTTPException(status_code=404, detail="Réalisation introuvable.")
    return {"deleted": True, "id": realisation_id}


# ------------------------------------------------------------------- registre

@app.get("/api/ledger", tags=["transactions"])
def ledger(
    q: str = "",
    level: str = "",
    client_id: int | None = None,
    limit: int = Query(default=200, ge=1, le=5000),
):
    with db.connect() as conn:
        items = db.list_transactions(conn, client_id=client_id, query=q, level=level, limit=limit)
        total = int(conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0])
    return {
        "count": len(items),
        "total": total,
        "transactions": items,
        "summary": {
            "expenses": round(sum(t["amount"] for t in items if t["direction"] == "out"), 2),
            "income": round(sum(t["amount"] for t in items if t["direction"] == "in"), 2),
            "alerts": sum(1 for t in items if t["level"] != "Normale"),
            "critical": sum(1 for t in items if t["level"] == "Critique"),
        },
    }


@app.get("/api/dashboard", tags=["tableau de bord"])
def dashboard():
    with db.connect() as conn:
        return db.dashboard(conn)


# ---------------------------------------------------------------------- imports

@app.post("/api/import", tags=["imports"])
def import_csv(body: ImportIn):
    try:
        with db.connect() as conn:
            return importer.import_content(
                conn,
                body.content,
                kind=body.kind,
                filename=body.filename,
                dry_run=body.dry_run,
                score_fn=engine.score_one,
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/imports", tags=["imports"])
def imports_list(limit: int = Query(default=20, ge=1, le=200)):
    with db.connect() as conn:
        return {"imports": db.list_imports(conn, limit=limit)}


@app.get("/api/import/template/{kind}", tags=["imports"])
def import_template(kind: str):
    if kind not in importer.TEMPLATES:
        raise HTTPException(status_code=404, detail="Modèle inconnu : clients, transactions ou realisations.")
    return Response(
        content="\ufeff" + importer.TEMPLATES[kind],
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="modele_{kind}.csv"'},
    )


@app.post("/api/demo/seed", tags=["imports"])
def demo_seed():
    with db.connect() as conn:
        stats = db.seed_demo(conn, score_fn=engine.score_one)
    return {"seeded": not stats.get("skipped"), **stats}


# ---------------------------------------------------------------------- exports

@app.get("/api/export/clients.csv", tags=["exports"])
def export_clients():
    with db.connect() as conn:
        headers, data = _clients_csv(conn)
    return _csv_response("sentinel_clients.csv", headers, data)


@app.get("/api/export/transactions.csv", tags=["exports"])
def export_transactions():
    with db.connect() as conn:
        headers, data = _transactions_csv(conn)
    return _csv_response("sentinel_transactions.csv", headers, data)


@app.get("/api/export/realisations.csv", tags=["exports"])
def export_realisations():
    with db.connect() as conn:
        headers, data = _realisations_csv(conn)
    return _csv_response("sentinel_realisations.csv", headers, data)


@app.get("/api/export/backup.zip", tags=["exports"])
def export_backup():
    buffer = io.BytesIO()
    with db.connect() as conn:
        exports = {
            "clients.csv": _clients_csv(conn),
            "transactions.csv": _transactions_csv(conn),
            "realisations.csv": _realisations_csv(conn),
        }
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, (headers, data) in exports.items():
            text = io.StringIO()
            text.write("\ufeff")
            writer = csv.writer(text, delimiter=";", lineterminator="\n")
            writer.writerow(headers)
            writer.writerows(data)
            archive.writestr(name, text.getvalue())
    return Response(
        content=buffer.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="sentinel_backup.zip"'},
    )


# ---------------------------------------------------------------------- racine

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
