"""Sentinel — import CSV intelligent (clients, transactions, réalisations).

Le principe : on ne demande pas à l'utilisateur de renommer ses colonnes.
On détecte le type de fichier, on associe les colonnes (français/anglais,
accents, majuscules, `;` ou `,`), on normalise les montants/dates/téléphones,
on rapproche les clients existants, puis on enregistre sans créer de doublons.

Chaque ligne est validée : les erreurs sont listées avec leur numéro de ligne
et n'empêchent pas l'import des lignes valides.
"""
from __future__ import annotations

import datetime as dt
import re
import unicodedata

from . import db
from .geo import DEFAULT_REGION, REGION_NAMES, clean_region, normalize_region

MAX_ROWS = 5000
MAX_ERRORS = 100


# --------------------------------------------------------------------- utilitaires

def fold(value) -> str:
    value = str(value or "").replace("’", "'").replace("‘", "'").strip().lower()
    value = unicodedata.normalize("NFKD", value)
    value = "".join(c for c in value if not unicodedata.combining(c))
    return " ".join(value.split())


def norm_header(value) -> str:
    text = fold(value)
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")


def parse_csv(text: str) -> tuple[list[str], list[list[str]]]:
    """Parse un CSV avec détection du séparateur (, ; tabulation)."""
    text = str(text or "").lstrip("\ufeff")
    first_line = next((line for line in text.splitlines() if line.strip()), "")
    counts = {d: first_line.count(d) for d in (",", ";", "\t")}
    delimiter = max(counts, key=counts.get) if any(counts.values()) else ","

    rows: list[list[str]] = []
    row: list[str] = []
    cell = ""
    quoted = False
    i = 0
    while i < len(text):
        char = text[i]
        if quoted:
            if char == '"':
                if i + 1 < len(text) and text[i + 1] == '"':
                    cell += '"'
                    i += 1
                else:
                    quoted = False
            else:
                cell += char
        else:
            if char == '"':
                quoted = True
            elif char == delimiter:
                row.append(cell)
                cell = ""
            elif char in "\r\n":
                if char == "\r" and i + 1 < len(text) and text[i + 1] == "\n":
                    i += 1
                row.append(cell)
                cell = ""
                if any(str(c).strip() for c in row):
                    rows.append(row)
                row = []
            else:
                cell += char
        i += 1
    if cell or row:
        row.append(cell)
        if any(str(c).strip() for c in row):
            rows.append(row)
    if not rows:
        raise ValueError("Fichier vide.")
    return [str(h).strip() for h in rows[0]], rows[1:]


def parse_amount(value) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace("\u202f", "").replace("\xa0", "").replace(" ", "")
    if not text:
        return None
    negative = text.startswith("(") and text.endswith(")") or text.startswith("-")
    text = re.sub(r"[^0-9,.\-]", "", text).replace("-", "")
    if not text:
        return None
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        parts = text.split(",")
        text = text.replace(",", ".") if len(parts) == 2 and len(parts[1]) in (1, 2) else text.replace(",", "")
    elif "." in text:
        parts = text.split(".")
        if len(parts) > 2:
            text = text.replace(".", "")
        elif len(parts) == 2 and len(parts[1]) == 3 and len(parts[0]) <= 3:
            text = text.replace(".", "")
    try:
        number = float(text)
    except ValueError:
        return None
    return -number if negative else number


def parse_bool(value) -> bool:
    return fold(value) in {"1", "true", "vrai", "oui", "yes", "y", "o", "x", "v"}


def parse_int(value, default=None):
    try:
        return int(float(str(value).strip().replace(" ", "").replace(",", ".")))
    except (TypeError, ValueError):
        return default


def parse_datetime(value) -> tuple[str | None, int | None]:
    """Renvoie (date ISO, heure) ou (None, None) si illisible."""
    text = str(value or "").strip()
    if not text:
        return None, None
    text = text.replace("T", " ").replace("Z", "").strip()
    text = re.sub(r"\+00:?00$", "", text).strip()
    formats = [
        "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
        "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y",
        "%d-%m-%Y %H:%M", "%d-%m-%Y", "%d.%m.%Y", "%d.%m.%y",
        "%Y/%m/%d", "%m/%d/%Y", "%d/%m/%y",
    ]
    for fmt in formats:
        try:
            parsed = dt.datetime.strptime(text, fmt)
            return parsed.isoformat(timespec="seconds"), parsed.hour
        except ValueError:
            continue
    try:
        parsed = dt.datetime.fromisoformat(text)
        return parsed.isoformat(timespec="seconds"), parsed.hour
    except ValueError:
        return None, None


def normalize_direction(value, category="", description="", amount: float = 0) -> str:
    text = fold(value)
    if text:
        if text in {"in", "entree", "credit", "cr", "revenu", "recette", "depot", "versement", "encaissement", "+"}:
            return "in"
        if text in {"out", "sortie", "debit", "dr", "depense", "achat", "retrait", "paiement", "-"}:
            return "out"
        if "credit" in text or "recu" in text or "entrant" in text:
            return "in"
        if "debit" in text or "sortant" in text or "depense" in text:
            return "out"
    joined = fold(f"{category} {description}")
    if any(word in joined for word in ("salaire", "revenu", "honoraire", "vente", "recette", "encaissement")):
        if not any(word in joined for word in ("paiement salaire", "paiement des salaires", "charge")):
            return "in"
    return "out" if amount >= 0 else "out"


def normalize_status(value) -> str:
    text = fold(value)
    if text in {"annule", "annulee", "cancel", "cancelled", "abandonne"}:
        return "annule"
    if text in {"en cours", "encours", "in progress", "progress", "demarre"}:
        return "en_cours"
    if text in {"planifie", "planifiee", "prevu", "prevue", "planned", "a venir"}:
        return "planifie"
    return "realise"


# ------------------------------------------------------------------------ colonnes

ALIASES = {
    "clients": {
        "external_id": ["external_id", "id_client", "identifiant", "code_client", "reference", "ref", "matricule", "id"],
        "full_name": ["nom_complet", "nom_prenom", "nom_et_prenom", "client", "customer", "name", "raison_sociale"],
        "first_name": ["first_name", "firstname", "prenom", "prenoms", "given_name"],
        "last_name": ["last_name", "lastname", "nom", "nom_famille", "nom_de_famille", "surname", "family_name"],
        "position": ["position", "poste", "fonction", "metier", "job", "title", "profession"],
        "company": ["company", "entreprise", "societe", "employeur", "organisation", "organization", "structure"],
        "salary": ["salary", "salaire", "salaire_mensuel", "revenu", "revenu_mensuel", "remuneration",
                   "salaire_net", "salaire_brut", "montant_salaire"],
        "phone": ["phone", "telephone", "tel", "numero", "numero_telephone", "mobile", "portable", "contact", "whatsapp"],
        "email": ["email", "mail", "e_mail", "courriel", "adresse_email"],
        "region": ["region", "country", "pays", "nationalite", "residence", "pays_residence",
                   "zone", "localisation", "lieu"],
        "city": ["city", "ville", "localite", "commune"],
        "hired_at": ["hired_at", "date_embauche", "embauche", "date_debut", "date_entree", "anciennete", "since"],
        "notes": ["notes", "note", "commentaire", "commentaires", "remarque", "observations"],
    },
    "transactions": {
        "external_id": ["transaction_id", "id_transaction", "id", "reference", "ref", "numero", "num_operation", "operation_id"],
        "client_external_id": ["client_id", "id_client", "code_client", "client_code", "identifiant_client"],
        "full_name": ["client", "nom_complet", "nom_client", "client_name", "customer", "name", "nom"],
        "first_name": ["first_name", "prenom", "firstname"],
        "last_name": ["last_name", "nom", "nom_famille", "surname"],
        "phone": ["phone", "telephone", "tel", "telephone_client", "mobile", "numero"],
        "email": ["email", "mail", "courriel", "adresse_email"],
        "occurred_at": ["occurred_at", "date", "date_operation", "date_transaction", "date_heure",
                        "datetime", "timestamp", "date_valeur", "date_paiement"],
        "amount": ["amount", "montant", "montant_fcfa", "somme", "valeur", "total", "prix"],
        "debit": ["debit", "montant_debit", "debits"],
        "credit": ["credit", "montant_credit", "credits"],
        "direction": ["direction", "sens", "type", "type_operation", "flux", "debit_credit", "nature_operation"],
        "category": ["category", "categorie", "type_depense", "rubrique", "nature"],
        "description": ["description", "libelle", "motif", "detail", "details", "intitule", "memo", "objet"],
        "region": ["region", "country", "pays", "pays_destination", "localisation", "destination",
                   "zone", "lieu"],
        "hour": ["hour", "heure", "heure_operation"],
        "new_beneficiary": ["new_beneficiary", "nouveau_beneficiaire", "beneficiaire_nouveau",
                            "nouveau_destinataire", "premier_virement"],
        "new_device": ["new_device", "nouvel_appareil", "appareil_nouveau", "nouvel_equipement"],
        "tx_last_hour": ["tx_last_hour", "transactions_derniere_heure", "velocite", "nb_transactions_1h",
                         "transactions_60min", "transactions_par_heure"],
        "label": ["label", "fraude", "is_fraud", "classe", "target"],
    },
    "realisations": {
        "external_id": ["realisation_id", "id_realisation", "id", "reference", "ref"],
        "client_external_id": ["client_id", "id_client", "code_client", "identifiant_client"],
        "full_name": ["client", "nom_complet", "nom_client", "client_name", "customer", "name", "nom"],
        "first_name": ["first_name", "prenom", "firstname"],
        "last_name": ["last_name", "nom", "nom_famille", "surname"],
        "phone": ["phone", "telephone", "tel", "mobile", "numero"],
        "email": ["email", "mail", "courriel"],
        "label": ["label", "realisation", "achievement", "titre", "intitule", "projet", "objectif", "libelle", "nom_projet"],
        "category": ["category", "categorie", "domaine", "secteur", "type"],
        "amount": ["amount", "montant", "valeur", "cout", "investissement", "budget"],
        "status": ["status", "statut", "etat", "avancement"],
        "achieved_at": ["achieved_at", "date", "date_realisation", "date_achevement", "date_fin", "date_livraison"],
        "notes": ["notes", "note", "commentaire", "commentaires", "description", "detail"],
    },
}

# Champs qui pèsent dans la détection automatique du type de fichier.
_SIGNALS = {
    "clients": {
        "salary": 4, "position": 3, "company": 3, "phone": 2, "email": 2,
        "hired_at": 2, "city": 2, "first_name": 1, "last_name": 1, "full_name": 1,
    },
    "transactions": {
        "amount": 3, "occurred_at": 2, "direction": 2, "debit": 3, "credit": 3,
        "category": 2, "new_beneficiary": 2, "new_device": 2, "tx_last_hour": 2,
        "description": 1, "region": 1, "hour": 1, "client_external_id": 2,
    },
    "realisations": {
        "label": 4, "status": 3, "achieved_at": 2, "amount": 1, "category": 1,
    },
}


def match_columns(headers: list[str], kind: str) -> tuple[dict[str, int], dict[str, str]]:
    normalized = [norm_header(h) for h in headers]
    mapping: dict[str, int] = {}
    for field, aliases in ALIASES[kind].items():
        for alias in aliases:
            alias = norm_header(alias)
            if alias in normalized:
                mapping[field] = normalized.index(alias)
                break
    names = {
        field: headers[index]
        for field, index in mapping.items()
        if index < len(headers)
    }
    return mapping, names


def detect_kind(headers: list[str]) -> tuple[str, dict[str, dict[str, str]]]:
    best_kind, best_score = "clients", 0.0
    matches: dict[str, dict[str, str]] = {}
    for kind in ("clients", "transactions", "realisations"):
        mapping, names = match_columns(headers, kind)
        matches[kind] = names
        score = sum(weight for field, weight in _SIGNALS[kind].items() if field in mapping)
        # Un fichier avec un montant mais aucun nom de client reste des transactions.
        if kind == "transactions" and "amount" in mapping and "label" not in mapping:
            score += 1
        if score > best_score:
            best_kind, best_score = kind, score
    if best_score < 2:
        return "clients", matches
    return best_kind, matches


# -------------------------------------------------------------------- rapprochement

class ClientIndex:
    def __init__(self, conn):
        self.conn = conn
        self.by_external: dict[str, dict] = {}
        self.by_phone: dict[str, dict] = {}
        self.by_email: dict[str, dict] = {}
        self.by_name: dict[str, dict] = {}
        for client in db.list_clients(conn):
            self.add(client)

    @staticmethod
    def name_key(first, last, full="") -> str:
        tokens = fold(full or f"{first or ''} {last or ''}").split()
        if not tokens:
            return ""
        return " ".join(sorted(tokens))

    def add(self, client: dict) -> None:
        if client.get("external_id"):
            self.by_external[str(client["external_id"]).strip().lower()] = client
        if client.get("phone_norm"):
            self.by_phone[client["phone_norm"]] = client
        if client.get("email"):
            self.by_email[str(client["email"]).strip().lower()] = client
        key = self.name_key(client.get("first_name"), client.get("last_name"))
        if key:
            self.by_name[key] = client

    def find(self, *, external_id="", phone="", email="", first="", last="", full="") -> dict | None:
        external_id = str(external_id or "").strip().lower()
        if external_id and external_id in self.by_external:
            return self.by_external[external_id]
        phone_norm = db.phone_key(phone)
        if phone_norm and phone_norm in self.by_phone:
            return self.by_phone[phone_norm]
        email = str(email or "").strip().lower()
        if email and email in self.by_email:
            return self.by_email[email]
        key = self.name_key(first, last, full)
        if key and key in self.by_name:
            return self.by_name[key]
        return None

    def resolve(self, *, external_id="", phone="", email="", first="", last="", full="", create=True, source="import") -> dict | None:
        found = self.find(external_id=external_id, phone=phone, email=email, first=first, last=last, full=full)
        if found or not create:
            return found
        first, last = split_name(first, last, full)
        if not (first or last or external_id):
            return None
        client_id = db.create_client(
            self.conn,
            {
                "external_id": external_id or None,
                "first_name": first,
                "last_name": last,
                "phone": phone,
                "email": email,
                "salary": 0,
                "region": DEFAULT_REGION,
                "source": source,
            },
        )
        created = db.get_client(self.conn, client_id)
        self.add(created)
        return created


def split_name(first, last, full="") -> tuple[str, str]:
    first = str(first or "").strip()
    last = str(last or "").strip()
    if first or last:
        if not first and len(last.split()) > 1:
            parts = last.split()
            return parts[0], " ".join(parts[1:])
        return first, last
    text = str(full or "").strip()
    if not text:
        return "", ""
    parts = text.split()
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], " ".join(parts[1:])


def _cell(row: list[str], mapping: dict[str, int], field: str, default="") -> str:
    index = mapping.get(field)
    if index is None or index >= len(row):
        return default
    return str(row[index]).strip()


# -------------------------------------------------------------------------- import

def import_content(
    conn,
    content: str,
    *,
    kind: str = "auto",
    filename: str = "import.csv",
    dry_run: bool = False,
    score_fn=None,
) -> dict:
    if len(content or "") > 6_000_000:
        raise ValueError("Fichier trop volumineux (limite : 6 Mo, 5 000 lignes).")
    headers, raw_rows = parse_csv(content)
    if len(raw_rows) > MAX_ROWS:
        raise ValueError(f"Trop de lignes ({len(raw_rows)}). Limite : {MAX_ROWS} lignes par import.")
    kind = (kind or "auto").lower()
    if kind not in {"auto", "clients", "transactions", "realisations"}:
        raise ValueError("Type d'import invalide : clients, transactions, realisations ou auto.")
    detected, matches = detect_kind(headers)
    actual = detected if kind == "auto" else kind
    mapping, mapped_names = match_columns(headers, actual)

    if actual == "clients":
        required = ("first_name", "last_name", "full_name")
        if not any(field in mapping for field in required):
            raise ValueError(
                "Impossible de trouver une colonne de nom (nom, prénom, nom complet ou client)."
            )
    elif actual == "transactions":
        if "amount" not in mapping and not ("debit" in mapping or "credit" in mapping):
            raise ValueError(
                "Colonne de montant introuvable. Utilisez « montant » / « amount » (ou debit/credit)."
            )
    else:
        if "label" not in mapping:
            raise ValueError(
                "Colonne de réalisation introuvable. Utilisez « réalisation », « projet » ou « label »."
            )

    mapping_view = {field: mapped_names[field] for field in mapping}
    unmapped = [h for h in headers if norm_header(h) not in {norm_header(v) for v in mapped_names.values()}]

    errors: list[dict] = []
    warnings: list[str] = []
    preview: list[dict] = []
    total = 0
    stats = {"created": 0, "updated": 0, "skipped": 0}
    index = ClientIndex(conn)
    now = dt.datetime.now(dt.timezone.utc)
    default_client = None

    if score_fn is None:
        from .engine import score_one as _score_one
        score_fn = _score_one

    def add_error(line, message):
        if len(errors) < MAX_ERRORS:
            errors.append({"line": line, "message": message})

    def add_warning(line, message):
        if len(warnings) < MAX_ERRORS:
            warnings.append(f"Ligne {line} : {message}")

    def canonical_region(value, line):
        text = str(value or "").strip()
        if not text:
            return DEFAULT_REGION
        region = normalize_region(text)
        if region is None:
            add_warning(
                line,
                f"région « {value} » non reconnue : Bamako utilisée par défaut. "
                f"Régions acceptées : {', '.join(REGION_NAMES)}.",
            )
            return DEFAULT_REGION
        return region

    for offset, row in enumerate(raw_rows, start=2):
        if not row or not any(str(c).strip() for c in row):
            continue
        total += 1
        try:
            if actual == "clients":
                result = _import_client_row(
                    conn, index, row, mapping, offset, add_error, add_warning,
                    canonical_region, dry_run,
                )
                if result:
                    if result == "created":
                        stats["created"] += 1
                    elif result == "updated":
                        stats["updated"] += 1
                    else:
                        stats["skipped"] += 1
            elif actual == "transactions":
                client = _resolve_transaction_client(
                    conn, index, row, mapping, offset, add_error, add_warning, dry_run
                )
                if client is None:
                    if default_client is None:
                        default_client = (
                            {"id": None, "first_name": "Client", "last_name": "non identifié"}
                            if dry_run
                            else index.resolve(
                                external_id="__unassigned__", first="Client", last="non identifié",
                                create=True, source="import",
                            )
                        )
                    client = default_client
                tx = _build_transaction(row, mapping, offset, add_error, add_warning, canonical_region, client)
                if tx is not None:
                    scored = score_fn(
                        {
                            "amount": tx["amount"], "hour": tx["hour"], "country": "Mali",
                            "new_beneficiary": tx["new_beneficiary"], "new_device": tx["new_device"],
                            "tx_last_hour": tx["tx_last_hour"],
                        }
                    )
                    if not dry_run:
                        _, ok = db.add_transaction(conn, client["id"], tx, scored)
                        stats["created" if ok else "skipped"] += 1
                    else:
                        stats["created"] += 1
                    if len(preview) < 8:
                        preview.append(
                            {
                                "line": offset, "client": f"{client['first_name']} {client['last_name']}".strip(),
                                "date": tx["occurred_at"][:10], "amount": tx["amount"],
                                "direction": tx["direction"], "category": tx["category"],
                                "region": tx["region"], "score": scored.get("score"),
                                "level": scored.get("level"),
                            }
                        )
            else:
                client = _resolve_transaction_client(
                    conn, index, row, mapping, offset, add_error, add_warning, dry_run
                )
                if client is None:
                    if default_client is None:
                        default_client = (
                            {"id": None, "first_name": "Client", "last_name": "non identifié"}
                            if dry_run
                            else index.resolve(
                                external_id="__unassigned__", first="Client", last="non identifié",
                                create=True, source="import",
                            )
                        )
                    client = default_client
                realisation = _build_realisation(row, mapping, offset, add_error)
                if realisation is not None:
                    if not dry_run:
                        _, ok = db.add_realisation(conn, client["id"], realisation)
                        stats["created" if ok else "skipped"] += 1
                    else:
                        stats["created"] += 1
                    if len(preview) < 8:
                        preview.append(
                            {
                                "line": offset,
                                "client": f"{client['first_name']} {client['last_name']}".strip(),
                                "label": realisation["label"], "amount": realisation["amount"],
                                "status": realisation["status"], "date": (realisation.get("achieved_at") or "")[:10],
                            }
                        )
        except Exception as exc:  # une ligne ne doit jamais bloquer tout l'import
            add_error(offset, str(exc))

    ready = total - len(errors)
    result = {
        "kind": actual,
        "detected": detected,
        "filename": filename,
        "headers": headers,
        "mapping": mapping_view,
        "unmapped": unmapped[:40],
        "total": total,
        "ready": max(ready, 0),
        "created": stats["created"],
        "updated": stats["updated"],
        "skipped": stats["skipped"],
        "errors": len(errors),
        "error_details": errors,
        "warnings": warnings,
        "preview": preview,
        "dry_run": dry_run,
    }
    if not dry_run:
        db.record_import(
            conn,
            actual,
            filename,
            {"total": total, "created": stats["created"], "updated": stats["updated"],
             "skipped": stats["skipped"], "errors": len(errors)},
            {"mapping": mapping_view, "error_details": errors, "warnings": warnings},
        )
    return result


def _import_client_row(
    conn, index, row, mapping, line, add_error, add_warning, canonical_region, dry_run=False
):
    external_id = _cell(row, mapping, "external_id")
    first = _cell(row, mapping, "first_name")
    last = _cell(row, mapping, "last_name")
    full = _cell(row, mapping, "full_name")
    first, last = split_name(first, last, full)
    if not (first or last):
        add_error(line, "nom du client manquant.")
        return None
    salary_raw = _cell(row, mapping, "salary")
    salary = parse_amount(salary_raw) if salary_raw else 0.0
    if salary is not None and salary < 0:
        add_error(line, "salaire négatif.")
        return None
    hired_raw = _cell(row, mapping, "hired_at")
    hired_at, _ = parse_datetime(hired_raw)
    if hired_raw and not hired_at:
        add_warning(line, f"date d'embauche « {hired_raw} » illisible, ignorée.")
    data = {
        "external_id": external_id or None,
        "first_name": first,
        "last_name": last,
        "position": _cell(row, mapping, "position"),
        "company": _cell(row, mapping, "company"),
        "salary": float(salary or 0),
        "phone": _cell(row, mapping, "phone"),
        "email": _cell(row, mapping, "email"),
        "region": canonical_region(_cell(row, mapping, "region"), line),
        "city": _cell(row, mapping, "city"),
        "hired_at": hired_at,
        "notes": _cell(row, mapping, "notes"),
        "source": "import",
    }
    existing = index.find(
        external_id=external_id, phone=data["phone"], email=data["email"], first=first, last=last
    )
    if existing:
        changes = {}
        for field, value in data.items():
            if field in {"external_id", "source"}:
                continue
            current = existing.get(field)
            if field == "salary":
                if value and value != float(current or 0):
                    changes[field] = value
            elif value and str(value) != str(current or ""):
                changes[field] = value
        if changes:
            if not dry_run:
                db.update_client(conn, existing["id"], changes)
            existing.update(changes)
            return "updated"
        return "skipped"
    if dry_run:
        return "created"
    client_id = db.create_client(conn, data)
    index.add(db.get_client(conn, client_id))
    return "created"


def _resolve_transaction_client(
    conn, index, row, mapping, line, add_error, add_warning, dry_run=False
):
    external = _cell(row, mapping, "client_external_id")
    phone = _cell(row, mapping, "phone")
    email = _cell(row, mapping, "email")
    first = _cell(row, mapping, "first_name")
    last = _cell(row, mapping, "last_name")
    full = _cell(row, mapping, "full_name")
    if not (external or phone or email or first or last or full):
        return None
    client = index.resolve(
        external_id=external, phone=phone, email=email, first=first, last=last, full=full,
        create=not dry_run, source="import",
    )
    if client is None and dry_run:
        first_name, last_name = split_name(first, last, full)
        return {
            "id": None,
            "external_id": external or None,
            "first_name": first_name or "Client",
            "last_name": last_name,
            "phone": phone,
            "email": email,
        }
    if client is None:
        add_error(line, "client impossible à identifier.")
    return client


def _amount_from_row(row, mapping, line, add_error):
    amount_raw = _cell(row, mapping, "amount")
    if amount_raw:
        amount = parse_amount(amount_raw)
        if amount is None:
            add_error(line, f"montant illisible : « {amount_raw} ».")
            return None, None
        return amount, None
    credit = parse_amount(_cell(row, mapping, "credit")) if "credit" in mapping else None
    debit = parse_amount(_cell(row, mapping, "debit")) if "debit" in mapping else None
    if credit and credit > 0:
        return credit, "in"
    if debit and debit > 0:
        return debit, "out"
    add_error(line, "montant manquant.")
    return None, None


def _build_transaction(row, mapping, line, add_error, add_warning, canonical_region, client):
    amount, forced_direction = _amount_from_row(row, mapping, line, add_error)
    if amount is None:
        return None
    if amount == 0:
        add_warning(line, "montant nul conservé.")
    occurred_raw = _cell(row, mapping, "occurred_at")
    occurred_at, parsed_hour = parse_datetime(occurred_raw)
    if occurred_raw and not occurred_at:
        add_warning(line, f"date « {occurred_raw} » illisible, date du jour utilisée.")
    if not occurred_at:
        occurred_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    hour = parse_int(_cell(row, mapping, "hour"), None)
    if hour is None:
        hour = parsed_hour if parsed_hour is not None else 12
    hour = max(0, min(23, hour))
    direction = forced_direction or normalize_direction(
        _cell(row, mapping, "direction"),
        _cell(row, mapping, "category"),
        _cell(row, mapping, "description"),
        amount,
    )
    return {
        "external_id": _cell(row, mapping, "external_id") or None,
        "occurred_at": occurred_at,
        "amount": abs(float(amount)),
        "direction": direction,
        "category": _cell(row, mapping, "category"),
        "description": _cell(row, mapping, "description"),
        "country": "Mali",
        "region": canonical_region(_cell(row, mapping, "region"), line),
        "hour": hour,
        "new_beneficiary": parse_bool(_cell(row, mapping, "new_beneficiary")),
        "new_device": parse_bool(_cell(row, mapping, "new_device")),
        "tx_last_hour": max(0, parse_int(_cell(row, mapping, "tx_last_hour"), 0) or 0),
    }


def _build_realisation(row, mapping, line, add_error):
    label = _cell(row, mapping, "label")
    if not label:
        add_error(line, "libellé de réalisation manquant.")
        return None
    amount = parse_amount(_cell(row, mapping, "amount")) if "amount" in mapping else 0
    if amount is not None and amount < 0:
        add_error(line, "montant négatif.")
        return None
    achieved_raw = _cell(row, mapping, "achieved_at")
    achieved_at, _ = parse_datetime(achieved_raw)
    return {
        "external_id": _cell(row, mapping, "external_id") or None,
        "label": label,
        "category": _cell(row, mapping, "category"),
        "amount": float(amount or 0),
        "status": normalize_status(_cell(row, mapping, "status")),
        "achieved_at": achieved_at,
        "notes": _cell(row, mapping, "notes"),
    }


# ----------------------------------------------------------------------- modèles CSV

TEMPLATES = {
    "clients": (
        "prenom,nom,poste,entreprise,salaire,telephone,email,region,ville,date_embauche,notes\n"
        "Aminata,Diarra,Directrice financière,Sahel Agro,1850000,+223 70 12 34 56,"
        "aminata.diarra@example.com,Bamako,Bamako,2022-03-01,Cliente historique\n"
        "Moussa,Keïta,Ingénieur logiciel,Tech Bamako,1250000,+223 76 98 76 54,"
        "moussa.keita@example.com,Bamako,Bamako,2023-09-15,\n"
        "Fatoumata,Sow,Commerçante,Sow Distribution,780000,+223 77 12 34 56,"
        "fatoumata.sow@example.com,Sikasso,Sikasso,2021-06-10,\n"
    ),
    "transactions": (
        "date,client,montant,sens,categorie,description,region,heure,nouveau_beneficiaire,"
        "nouvel_appareil,transactions_derniere_heure\n"
        "2026-11-04,Aminata Diarra,75000,sortie,courses,Marché de Bamako,Bamako,10,non,non,1\n"
        "2026-11-05,Moussa Keïta,1800000,sortie,transfert,Virement reçu,Ségou,22,oui,non,2\n"
        "2026-11-06,Fatoumata Sow,7500000,sortie,transfert,Paiement suspect,Gao,"
        "3,oui,oui,5\n"
        "2026-11-07,Aminata Diarra,1850000,entree,salaire,Salaire novembre,Bamako,9,non,non,0\n"
    ),
    "realisations": (
        "date,client,realisation,categorie,montant,statut,notes\n"
        "2026-09-12,Aminata Diarra,Achat véhicule,mobilité,4500000,réalisé,Voiture familiale\n"
        "2026-10-01,Moussa Keïta,Creation entreprise,entrepreneuriat,2500000,en cours,"
        "Société de développement\n"
        "2026-06-20,Fatoumata Sow,Ouverture boutique,commerce,3200000,réalisé,Sikasso\n"
    ),
}
