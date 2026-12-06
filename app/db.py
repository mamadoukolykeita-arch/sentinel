"""Sentinel — stockage SQLite : clients, transactions, réalisations, imports.

Aucune dépendance externe. Le fichier est configurable via DATABASE_PATH.
Pour un déploiement multi-utilisateurs, remplacer par PostgreSQL (voir README).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import pathlib
import random
import re
import sqlite3
from contextlib import contextmanager

from .geo import DEFAULT_REGION, REGION_NAMES, clean_region, normalize_region
from .risk import compute_profile

ROOT = pathlib.Path(__file__).resolve().parent.parent
DB_PATH = pathlib.Path(os.getenv("DATABASE_PATH", ROOT / "data" / "sentinel.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS clients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    external_id TEXT,
    first_name TEXT NOT NULL DEFAULT '',
    last_name TEXT NOT NULL DEFAULT '',
    position TEXT DEFAULT '',
    company TEXT DEFAULT '',
    salary REAL NOT NULL DEFAULT 0,
    phone TEXT DEFAULT '',
    phone_norm TEXT DEFAULT '',
    email TEXT DEFAULT '',
    country TEXT DEFAULT 'Mali',
    region TEXT DEFAULT 'Bamako',
    city TEXT DEFAULT '',
    hired_at TEXT,
    notes TEXT DEFAULT '',
    source TEXT DEFAULT 'manual',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    external_id TEXT,
    occurred_at TEXT NOT NULL,
    amount REAL NOT NULL,
    direction TEXT NOT NULL CHECK (direction IN ('in', 'out')),
    category TEXT DEFAULT '',
    description TEXT DEFAULT '',
    country TEXT DEFAULT 'Mali',
    region TEXT DEFAULT 'Bamako',
    hour INTEGER NOT NULL DEFAULT 12,
    new_beneficiary INTEGER NOT NULL DEFAULT 0,
    new_device INTEGER NOT NULL DEFAULT 0,
    tx_last_hour INTEGER NOT NULL DEFAULT 0,
    score REAL NOT NULL DEFAULT 0,
    level TEXT NOT NULL DEFAULT 'Normale',
    decision TEXT NOT NULL DEFAULT 'allow',
    rules_score INTEGER NOT NULL DEFAULT 0,
    ml_probability REAL,
    anomaly INTEGER NOT NULL DEFAULT 0,
    fingerprint TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS realisations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    external_id TEXT,
    label TEXT NOT NULL,
    category TEXT DEFAULT '',
    amount REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'realise',
    achieved_at TEXT,
    notes TEXT DEFAULT '',
    fingerprint TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS imports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    filename TEXT DEFAULT '',
    total INTEGER NOT NULL DEFAULT 0,
    created INTEGER NOT NULL DEFAULT 0,
    updated INTEGER NOT NULL DEFAULT 0,
    skipped INTEGER NOT NULL DEFAULT 0,
    errors INTEGER NOT NULL DEFAULT 0,
    details TEXT DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_clients_external ON clients(external_id);
CREATE INDEX IF NOT EXISTS idx_clients_phone ON clients(phone_norm);
CREATE INDEX IF NOT EXISTS idx_clients_email ON clients(email);
CREATE INDEX IF NOT EXISTS idx_tx_client ON transactions(client_id);
CREATE INDEX IF NOT EXISTS idx_tx_date ON transactions(occurred_at);
CREATE UNIQUE INDEX IF NOT EXISTS ux_tx_fingerprint ON transactions(fingerprint);
CREATE INDEX IF NOT EXISTS idx_real_client ON realisations(client_id);
CREATE UNIQUE INDEX IF NOT EXISTS ux_real_fingerprint ON realisations(fingerprint);
CREATE INDEX IF NOT EXISTS idx_imports_date ON imports(created_at);
"""

# Colonnes ajoutées après la première version : migration douce des bases existantes.
_MIGRATIONS = {
    "transactions": {
        "score": "REAL NOT NULL DEFAULT 0",
        "level": "TEXT NOT NULL DEFAULT 'Normale'",
        "decision": "TEXT NOT NULL DEFAULT 'allow'",
        "rules_score": "INTEGER NOT NULL DEFAULT 0",
        "ml_probability": "REAL",
        "anomaly": "INTEGER NOT NULL DEFAULT 0",
        "fingerprint": "TEXT NOT NULL DEFAULT ''",
        "region": "TEXT DEFAULT 'Bamako'",
    },
    "clients": {
        "external_id": "TEXT",
        "phone_norm": "TEXT DEFAULT ''",
        "source": "TEXT DEFAULT 'manual'",
        "region": "TEXT DEFAULT 'Bamako'",
    },
    "realisations": {
        "external_id": "TEXT",
        "fingerprint": "TEXT NOT NULL DEFAULT ''",
    },
    "imports": {
        "details": "TEXT DEFAULT ''",
    },
}


def utcnow() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def today() -> str:
    return dt.date.today().isoformat()


@contextmanager
def connect():
    """Connexion courte par requête (thread-safe), commit/rollback automatique."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        for table, columns in _MIGRATIONS.items():
            existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
            for column, ddl in columns.items():
                if column not in existing:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
        # Les anciennes bases n'avaient pas d'index unique : on évite les doublons vides.
        conn.execute("UPDATE transactions SET fingerprint = 'legacy-' || id WHERE fingerprint = ''")
        conn.execute("UPDATE realisations SET fingerprint = 'legacy-' || id WHERE fingerprint = ''")


def rows(result) -> list[dict]:
    return [dict(r) for r in result]


def fold(value) -> str:
    import unicodedata

    value = str(value or "").replace("’", "'").replace("‘", "'").strip().lower()
    value = unicodedata.normalize("NFKD", value)
    value = "".join(c for c in value if not unicodedata.combining(c))
    return " ".join(value.split())


def phone_key(phone) -> str:
    digits = re.sub(r"\D", "", str(phone or ""))
    return digits[-9:] if digits else ""


def fingerprint(*parts) -> str:
    raw = "|".join(str(p if p is not None else "") for p in parts)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def clean_country(value) -> tuple[str, bool]:
    """Compatibilité : le pays est toujours le Mali.

    Le second élément indique si la valeur fournie ne correspond pas à une
    région malienne connue (elle est alors remplacée par Bamako).
    """
    text = str(value or "").strip()
    if not text:
        return "Mali", False
    return "Mali", normalize_region(text) is None


# --------------------------------------------------------------------------- clients

def get_client(conn, client_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM clients WHERE id = ?", (client_id,)).fetchone()
    return dict(row) if row else None


def list_clients(conn, query: str = "", limit: int | None = None) -> list[dict]:
    sql = "SELECT * FROM clients"
    args: list = []
    if query:
        like = f"%{fold(query)}%"
        sql += (
            " WHERE lower(first_name || ' ' || last_name) LIKE ?"
            " OR lower(company) LIKE ? OR lower(phone) LIKE ? OR lower(email) LIKE ?"
            " OR lower(position) LIKE ?"
        )
        args = [like, like, like, like, like]
    sql += " ORDER BY last_name COLLATE NOCASE, first_name COLLATE NOCASE, id"
    if limit:
        sql += " LIMIT ?"
        args.append(limit)
    return rows(conn.execute(sql, args).fetchall())


def create_client(conn, data: dict) -> int:
    now = utcnow()
    region_value = data.get("region")
    if not region_value and data.get("country"):
        region_value = data.get("country")
    region = clean_region(region_value, DEFAULT_REGION)
    cur = conn.execute(
        """INSERT INTO clients
        (external_id, first_name, last_name, position, company, salary, phone, phone_norm,
         email, country, region, city, hired_at, notes, source, created_at, updated_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            (data.get("external_id") or None),
            str(data.get("first_name") or "").strip(),
            str(data.get("last_name") or "").strip(),
            str(data.get("position") or "").strip(),
            str(data.get("company") or "").strip(),
            float(data.get("salary") or 0),
            str(data.get("phone") or "").strip(),
            phone_key(data.get("phone")),
            str(data.get("email") or "").strip().lower(),
            "Mali",
            region,
            str(data.get("city") or "").strip(),
            (data.get("hired_at") or None),
            str(data.get("notes") or "").strip(),
            str(data.get("source") or "manual"),
            now,
            now,
        ),
    )
    return int(cur.lastrowid)


def update_client(conn, client_id: int, data: dict) -> None:
    fields = [
        "first_name", "last_name", "position", "company", "salary", "phone", "email",
        "region", "city", "hired_at", "notes", "external_id",
    ]
    sets, args = [], []
    for field in fields:
        if field not in data:
            continue
        value = data[field]
        if field == "salary":
            value = float(value or 0)
        elif field == "region":
            value = clean_region(value, DEFAULT_REGION)
        elif field in ("first_name", "last_name", "position", "company", "phone", "city", "notes"):
            value = str(value or "").strip()
        elif field == "email":
            value = str(value or "").strip().lower()
        sets.append(f"{field} = ?")
        args.append(value)
    if "phone" in data:
        sets.append("phone_norm = ?")
        args.append(phone_key(data.get("phone")))
    sets.append("updated_at = ?")
    args.extend([utcnow(), client_id])
    conn.execute(f"UPDATE clients SET {', '.join(sets)} WHERE id = ?", args)


def delete_client(conn, client_id: int) -> bool:
    cur = conn.execute("DELETE FROM clients WHERE id = ?", (client_id,))
    return cur.rowcount > 0


def count_clients(conn) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM clients").fetchone()[0])


# ---------------------------------------------------------------------- transactions

def add_transaction(conn, client_id: int, data: dict, scored: dict | None = None) -> tuple[int | None, bool]:
    """Insère une transaction ; renvoie (id, créée). Les doublons sont ignorés."""
    scored = scored or {}
    occurred_at = str(data.get("occurred_at") or utcnow())
    amount = abs(float(data.get("amount") or 0))
    direction = "in" if str(data.get("direction") or "out").lower() in ("in", "entree", "entrée", "credit", "crédit") else "out"
    region = clean_region(data.get("region") or data.get("country"), DEFAULT_REGION)
    external_id = data.get("external_id") or None
    fp = fingerprint(
        client_id, external_id or "", occurred_at, round(amount, 2), direction,
        data.get("description") or "", data.get("category") or "", region,
    )
    cur = conn.execute(
        """INSERT OR IGNORE INTO transactions
        (client_id, external_id, occurred_at, amount, direction, category, description,
         country, region, hour, new_beneficiary, new_device, tx_last_hour, score, level, decision,
         rules_score, ml_probability, anomaly, fingerprint, created_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            client_id,
            external_id,
            occurred_at,
            amount,
            direction,
            str(data.get("category") or "").strip(),
            str(data.get("description") or "").strip(),
            "Mali",
            region,
            int(data.get("hour") if data.get("hour") is not None else 12),
            int(bool(data.get("new_beneficiary"))),
            int(bool(data.get("new_device"))),
            int(data.get("tx_last_hour") or 0),
            float(scored.get("score") or 0),
            str(scored.get("level") or "Normale"),
            str(scored.get("decision") or "allow"),
            int(scored.get("rules_score") or 0),
            scored.get("ml_probability"),
            int(bool(scored.get("anomaly"))),
            fp,
            utcnow(),
        ),
    )
    return (int(cur.lastrowid) if cur.rowcount else None), bool(cur.rowcount)


def get_transaction(conn, tx_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone()
    return dict(row) if row else None


def list_transactions(
    conn,
    client_id: int | None = None,
    query: str = "",
    level: str = "",
    limit: int = 200,
) -> list[dict]:
    sql = (
        "SELECT t.*, c.first_name || ' ' || c.last_name AS client_name, "
        "c.company AS client_company FROM transactions t "
        "JOIN clients c ON c.id = t.client_id"
    )
    where, args = [], []
    if client_id is not None:
        where.append("t.client_id = ?")
        args.append(client_id)
    if query:
        like = f"%{fold(query)}%"
        where.append(
            "(lower(c.first_name || ' ' || c.last_name) LIKE ? OR lower(t.description) LIKE ? "
            "OR lower(t.category) LIKE ? OR lower(t.external_id) LIKE ?)"
        )
        args.extend([like, like, like, like])
    if level and level != "all":
        where.append("t.level = ?")
        args.append(level)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY t.occurred_at DESC, t.id DESC LIMIT ?"
    args.append(limit)
    return rows(conn.execute(sql, args).fetchall())


def delete_transaction(conn, tx_id: int) -> bool:
    return conn.execute("DELETE FROM transactions WHERE id = ?", (tx_id,)).rowcount > 0


def set_transaction_decision(conn, tx_id: int, decision: str) -> bool:
    return conn.execute(
        "UPDATE transactions SET decision = ? WHERE id = ?", (decision, tx_id)
    ).rowcount > 0


# ---------------------------------------------------------------------- réalisations

def add_realisation(conn, client_id: int, data: dict) -> tuple[int | None, bool]:
    achieved_at = str(data.get("achieved_at") or "")
    label = str(data.get("label") or "").strip()
    fp = fingerprint(
        client_id, data.get("external_id") or "", label, achieved_at,
        round(float(data.get("amount") or 0), 2),
    )
    cur = conn.execute(
        """INSERT OR IGNORE INTO realisations
        (client_id, external_id, label, category, amount, status, achieved_at, notes, fingerprint, created_at)
        VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (
            client_id,
            data.get("external_id") or None,
            label,
            str(data.get("category") or "").strip(),
            float(data.get("amount") or 0),
            str(data.get("status") or "realise").strip().lower(),
            achieved_at or None,
            str(data.get("notes") or "").strip(),
            fp,
            utcnow(),
        ),
    )
    return (int(cur.lastrowid) if cur.rowcount else None), bool(cur.rowcount)


def list_realisations(conn, client_id: int | None = None) -> list[dict]:
    sql = (
        "SELECT r.*, c.first_name || ' ' || c.last_name AS client_name "
        "FROM realisations r JOIN clients c ON c.id = r.client_id"
    )
    args: list = []
    if client_id is not None:
        sql += " WHERE r.client_id = ?"
        args.append(client_id)
    sql += " ORDER BY COALESCE(r.achieved_at, '') DESC, r.id DESC"
    return rows(conn.execute(sql, args).fetchall())


def delete_realisation(conn, realisation_id: int) -> bool:
    return conn.execute("DELETE FROM realisations WHERE id = ?", (realisation_id,)).rowcount > 0


# ----------------------------------------------------------------------- imports

def record_import(conn, kind: str, filename: str, stats: dict, details: dict | None = None) -> int:
    cur = conn.execute(
        """INSERT INTO imports
        (kind, filename, total, created, updated, skipped, errors, details, created_at)
        VALUES (?,?,?,?,?,?,?,?,?)""",
        (
            kind,
            filename,
            int(stats.get("total") or 0),
            int(stats.get("created") or 0),
            int(stats.get("updated") or 0),
            int(stats.get("skipped") or 0),
            int(stats.get("errors") or 0),
            json.dumps(details or {}, ensure_ascii=False)[:20000],
            utcnow(),
        ),
    )
    return int(cur.lastrowid)


def list_imports(conn, limit: int = 20) -> list[dict]:
    return rows(
        conn.execute(
            "SELECT * FROM imports ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    )


# ----------------------------------------------------------------------- profils

def client_bundle(conn, client_id: int, tx_limit: int = 200) -> dict | None:
    client = get_client(conn, client_id)
    if not client:
        return None
    # Le profil est calculé sur TOUTES les transactions, pas seulement celles affichées.
    all_txs = list_transactions(conn, client_id=client_id, limit=5000)
    realisations = list_realisations(conn, client_id=client_id)
    scored = [{"score": t["score"], "level": t["level"]} for t in all_txs]
    profile = compute_profile(client, all_txs, realisations, scored)
    return {
        "client": client,
        "profile": profile,
        "transactions": all_txs[:tx_limit],
        "realisations": realisations,
    }


def client_overview(conn, query: str = "", limit: int = 500) -> list[dict]:
    clients = list_clients(conn, query=query, limit=limit)
    if not clients:
        return []
    ids = [c["id"] for c in clients]
    marks = ",".join("?" for _ in ids)
    tx_by: dict[int, list[dict]] = {i: [] for i in ids}
    for row in conn.execute(
        f"SELECT id, client_id, amount, direction, score, level FROM transactions "
        f"WHERE client_id IN ({marks}) ORDER BY occurred_at DESC, id DESC",
        ids,
    ):
        tx_by[row["client_id"]].append(dict(row))
    real_by: dict[int, list[dict]] = {i: [] for i in ids}
    for row in conn.execute(
        f"SELECT * FROM realisations WHERE client_id IN ({marks})", ids
    ):
        real_by[row["client_id"]].append(dict(row))

    out = []
    for client in clients:
        txs = tx_by.get(client["id"], [])
        scored = [{"score": t["score"], "level": t["level"]} for t in txs]
        profile = compute_profile(client, txs, real_by.get(client["id"], []), scored)
        out.append(
            {
                **client,
                "name": f"{client['first_name']} {client['last_name']}".strip(),
                "tx_count": len(txs),
                "risk_score": profile["risk_score"],
                "level": profile["level"],
                "financial_health": profile["financial_health"],
                "alerts": profile["metrics"]["alerts"],
                "critical": profile["metrics"]["critical"],
            }
        )
    return out


# ---------------------------------------------------------------------- tableau de bord

def dashboard(conn) -> dict:
    clients = client_overview(conn, limit=500)
    totals = dict(
        conn.execute(
            """SELECT
                COUNT(*) AS tx_count,
                COALESCE(SUM(CASE WHEN direction='out' THEN amount END), 0) AS expenses,
                COALESCE(SUM(CASE WHEN direction='in' THEN amount END), 0) AS income,
                COALESCE(SUM(CASE WHEN level!='Normale' THEN 1 ELSE 0 END), 0) AS alerts,
                COALESCE(SUM(CASE WHEN level='Critique' THEN 1 ELSE 0 END), 0) AS critical,
                COALESCE(AVG(CASE WHEN direction='out' THEN score END), 0) AS avg_score
            FROM transactions"""
        ).fetchone()
    )
    realisations = dict(
        conn.execute(
            "SELECT COUNT(*) AS count, COALESCE(SUM(amount), 0) AS total FROM realisations"
        ).fetchone()
    )

    months: dict[str, dict] = {}
    for row in conn.execute(
        """SELECT substr(occurred_at, 1, 7) AS month, direction,
                  SUM(amount) AS total, COUNT(*) AS n,
                  SUM(CASE WHEN level!='Normale' THEN 1 ELSE 0 END) AS alerts
           FROM transactions GROUP BY month, direction ORDER BY month"""
    ):
        bucket = months.setdefault(
            row["month"], {"month": row["month"], "income": 0.0, "expenses": 0.0, "count": 0, "alerts": 0}
        )
        bucket["income" if row["direction"] == "in" else "expenses"] += float(row["total"] or 0)
        bucket["count"] += int(row["n"] or 0)
        bucket["alerts"] += int(row["alerts"] or 0)
    monthly = sorted(months.values(), key=lambda m: m["month"])[-8:]

    regions = rows(
        conn.execute(
            "SELECT region, COUNT(*) AS count, COALESCE(SUM(amount), 0) AS total "
            "FROM transactions GROUP BY region ORDER BY count DESC LIMIT 20"
        ).fetchall()
    )
    for item in regions:
        item["name"] = item.get("region") or DEFAULT_REGION
    recent = list_transactions(conn, limit=8)
    top = sorted(clients, key=lambda c: c["risk_score"], reverse=True)[:6]
    leaders = sorted(clients, key=lambda c: c["financial_health"], reverse=True)[:6]
    salaries = [float(c["salary"] or 0) for c in clients if float(c["salary"] or 0) > 0]

    return {
        "clients": {
            "count": len(clients),
            "salary_total": round(sum(salaries), 2),
            "salary_avg": round(sum(salaries) / len(salaries), 2) if salaries else 0,
            "companies": len({c["company"] for c in clients if c["company"]}),
        },
        "transactions": {k: round(v, 2) if isinstance(v, float) else int(v) for k, v in totals.items()},
        "realisations": {k: round(v, 2) if isinstance(v, float) else int(v) for k, v in realisations.items()},
        "monthly": monthly,
        "regions": regions,
        "countries": regions,  # compatibilité avec l'ancienne interface
        "recent_transactions": recent,
        "top_risk": [
            {k: c[k] for k in ("id", "name", "company", "salary", "risk_score", "level", "tx_count")}
            for c in top
        ],
        "top_health": [
            {k: c[k] for k in ("id", "name", "company", "financial_health", "risk_score", "level")}
            for c in leaders
        ],
        "recent_imports": list_imports(conn, limit=5),
    }


# ---------------------------------------------------------------------- démonstration

_DEMO_CLIENTS = [
    ("Aminata", "Diarra", "Directrice financière", "Sahel Agro", 1_850_000, "Bamako", "Bamako"),
    ("Moussa", "Keïta", "Ingénieur logiciel", "Tech Bamako", 1_250_000, "Bamako", "Bamako"),
    ("Fatoumata", "Sow", "Commerçante", "Sow Distribution", 780_000, "Sikasso", "Sikasso"),
    ("Ibrahim", "Coulibaly", "Chef de projet", "Orange Mali", 1_420_000, "Koulikoro", "Koulikoro"),
    ("Awa", "Traoré", "Pharmacienne", "Pharmacie du Fleuve", 960_000, "Ségou", "Ségou"),
    ("Seydou", "Camara", "Consultant", "Cabinet Camara", 2_100_000, "Kayes", "Kayes"),
    ("Mariam", "Sidibé", "Enseignante", "Lycée Askia", 540_000, "Gao", "Gao"),
    ("Oumar", "Bah", "Import-export", "Bah Trading", 3_400_000, "Mopti", "Mopti"),
    ("Kadiatou", "Maïga", "Médecin", "Clinique Espoir", 1_650_000, "Bamako", "Bamako"),
    ("Boubacar", "Diallo", "Chauffeur", "Transport Diallo", 320_000, "Kayes", "Kayes"),
    ("Hawa", "Koné", "Architecte", "Atelier K", 1_780_000, "Bougouni", "Bougouni"),
    ("Cheick", "Touré", "Analyste", "Banque Atlantique", 1_950_000, "Bamako", "Bamako"),
]

_DEMO_REALISATIONS = [
    ("Achat véhicule", "mobilite", 4_500_000),
    ("Création d’entreprise", "entrepreneuriat", 2_500_000),
    ("Formation professionnelle", "education", 450_000),
    ("Achat terrain", "immobilier", 8_000_000),
    ("Équipement informatique", "materiel", 900_000),
    ("Ouverture boutique", "commerce", 3_200_000),
]


def seed_demo(conn, score_fn) -> dict:
    """Crée un jeu de démonstration réaliste si la base est vide. Idempotent."""
    existing = count_clients(conn)
    if existing:
        return {"created": 0, "transactions": 0, "realisations": 0, "skipped": True}
    rnd = random.Random(20261206)
    now = dt.datetime.now(dt.timezone.utc)
    created_tx = created_real = 0
    for index, (first, last, position, company, salary, region, city) in enumerate(_DEMO_CLIENTS):
        client_id = create_client(
            conn,
            {
                "external_id": f"DEMO-{index + 1:03d}",
                "first_name": first,
                "last_name": last,
                "position": position,
                "company": company,
                "salary": salary,
                "phone": f"+223 7{rnd.randint(10, 99)} {rnd.randint(10, 99)} {rnd.randint(10, 99)} {rnd.randint(10, 99)}",
                "email": f"{fold(first)}.{fold(last).replace(' ', '')}@example.com",
                "region": region,
                "city": city,
                "hired_at": (now - dt.timedelta(days=rnd.randint(200, 2200))).date().isoformat(),
                "notes": "Client de démonstration.",
                "source": "demo",
            },
        )
        for _ in range(rnd.randint(7, 16)):
            days_back = rnd.randint(0, 170)
            hour = rnd.choice([8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 21, 23, 2, 4])
            occurred = (now - dt.timedelta(days=days_back)).replace(
                hour=hour, minute=rnd.randint(0, 59), second=0, microsecond=0
            )
            risky = rnd.random() < 0.16
            direction = "in" if rnd.random() < 0.18 else "out"
            monthly = salary / 12
            amount = round(
                (rnd.uniform(0.5, 4.0) * salary if risky else rnd.uniform(0.05, 0.9) * monthly) / 500
            ) * 500
            if direction == "in":
                amount = round(rnd.uniform(0.6, 1.0) * salary / 500) * 500
            payload = {
                "external_id": None,
                "occurred_at": occurred.isoformat(timespec="seconds"),
                "amount": amount,
                "direction": direction,
                "category": rnd.choice(
                    ["salaire", "loyer", "courses", "transport", "santé", "scolarité", "restaurant", "transfert"]
                    if direction == "out" else ["salaire", "honoraires", "vente"]
                ),
                "description": rnd.choice(
                    ["Paiement fournisseur", "Frais de scolarité", "Transfert famille", "Achat matériel",
                     "Restaurant", "Carburant", "Loyer bureau", "Honoraires mission"]
                ),
                "region": rnd.choice(REGION_NAMES),
                "country": "Mali",
                "hour": hour,
                "new_beneficiary": risky and rnd.random() < 0.7,
                "new_device": risky and rnd.random() < 0.4,
                "tx_last_hour": rnd.randint(4, 7) if risky and rnd.random() < 0.5 else rnd.randint(0, 2),
            }
            scored = score_fn(payload)
            _, ok = add_transaction(conn, client_id, payload, scored)
            created_tx += int(ok)
        for label, category, base_amount in rnd.sample(_DEMO_REALISATIONS, rnd.randint(0, 2)):
            months_back = rnd.randint(1, 10)
            achieved = (now - dt.timedelta(days=months_back * 30)).date().isoformat()
            _, ok = add_realisation(
                conn,
                client_id,
                {
                    "label": label,
                    "category": category,
                    "amount": round(base_amount * rnd.uniform(0.8, 1.2) / 500) * 500,
                    "status": "realise",
                    "achieved_at": achieved,
                    "notes": "Réalisation de démonstration.",
                },
            )
            created_real += int(ok)
    return {
        "created": count_clients(conn),
        "transactions": created_tx,
        "realisations": created_real,
        "skipped": False,
    }
