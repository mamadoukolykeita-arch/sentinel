"""Sentinel — règles métier (score 0-100), normalisation des pays et niveaux.

Le score final combine :
  - les règles métier (explicables, auditables) ;
  - la probabilité de fraude du Random Forest ;
  - un bonus si l'Isolation Forest détecte un profil atypique.
"""
from __future__ import annotations

import unicodedata

PAYS = ["Mali", "Sénégal", "Côte d’Ivoire", "France", "Dubaï", "Pays sous surveillance"]
FEATURES = ["amount", "hour", "country_risk", "new_beneficiary", "new_device", "tx_last_hour"]

# Pondérations du score final (faciles à ajuster par le responsable conformité).
RULES_WEIGHT = 0.5
ML_WEIGHT = 0.5
ANOMALY_BONUS = 5.0

# Alias acceptés (codes ISO, variantes d'apostrophe, accents, langues).
_COUNTRY_ALIASES = {
    "mali": "Mali", "ml": "Mali", "mli": "Mali",
    "senegal": "Sénégal", "sn": "Sénégal", "sen": "Sénégal",
    "cote divoire": "Côte d’Ivoire", "cote d ivoire": "Côte d’Ivoire",
    "cote d'ivoire": "Côte d’Ivoire", "cote d’ivoire": "Côte d’Ivoire",
    "ci": "Côte d’Ivoire", "civ": "Côte d’Ivoire", "ivory coast": "Côte d’Ivoire",
    "france": "France", "fr": "France", "fra": "France",
    "dubai": "Dubaï", "dubaï": "Dubaï", "dubaï ": "Dubaï",
    "ae": "Dubaï", "are": "Dubaï", "uae": "Dubaï",
    "emirats arabes unis": "Dubaï", "émirats arabes unis": "Dubaï",
    "pays sous surveillance": "Pays sous surveillance",
    "surveillance": "Pays sous surveillance", "risque": "Pays sous surveillance",
    "sanctioned": "Pays sous surveillance", "high risk": "Pays sous surveillance",
    "high-risk": "Pays sous surveillance",
}


def _fold(value: str) -> str:
    """Minuscules, sans accents, apostrophes uniformisées, espaces compactés."""
    value = value.replace("’", "'").replace("‘", "'").strip().lower()
    value = unicodedata.normalize("NFKD", value)
    value = "".join(c for c in value if not unicodedata.combining(c))
    return " ".join(value.split())


def normalize_country(country: str) -> str:
    """Renvoie le nom canonique d'un pays, ou lève ValueError."""
    canonical = _COUNTRY_ALIASES.get(_fold(country))
    if canonical is None:
        raise ValueError(
            f"Pays inconnu : {country!r}. Valeurs acceptées : {', '.join(PAYS)} "
            "(codes ISO aussi acceptés : ML, SN, CI, FR, AE)."
        )
    return canonical


def country_risk(country: str) -> int:
    if country == "Pays sous surveillance":
        return 2
    return 1 if country in ("France", "Dubaï") else 0


def rules_breakdown(amount, hour, country, new_beneficiary, new_device, tx_last_hour):
    """Détail des règles : liste (libellé, points) + score plafonné à 100."""
    factors: list[tuple[str, int]] = []
    if amount > 5_000_000:
        factors.append(("Montant très élevé", 35))
    elif amount > 1_000_000:
        factors.append(("Montant élevé", 25))
    if hour <= 5:
        factors.append(("Transaction nocturne", 15))
    cr = country_risk(country)
    if cr == 2:
        factors.append(("Pays à risque", 25))
    elif cr == 1:
        factors.append(("Destination étrangère hors zone", 10))
    if new_beneficiary:
        factors.append(("Nouveau bénéficiaire", 15))
    if new_device:
        factors.append(("Nouvel appareil", 10))
    if tx_last_hour > 3:
        factors.append(("Fréquence anormale", 20))
    return factors, min(sum(p for _, p in factors), 100)


def rules_score(amount, hour, country, new_beneficiary, new_device, tx_last_hour):
    """Score règles + explications lisibles (compatibilité ascendante)."""
    factors, score = rules_breakdown(
        amount, hour, country, new_beneficiary, new_device, tx_last_hour
    )
    return score, [f"{label} (+{points})" for label, points in factors]


def level(score: float) -> str:
    return "Critique" if score >= 65 else "Suspecte" if score >= 35 else "Normale"


def advice(lvl: str) -> str:
    return {
        "Critique": "Bloquer et contacter le client.",
        "Suspecte": "Vérification manuelle requise.",
        "Normale": "Valider automatiquement.",
    }[lvl]


def decision(lvl: str) -> str:
    return {"Critique": "block", "Suspecte": "review", "Normale": "allow"}[lvl]
