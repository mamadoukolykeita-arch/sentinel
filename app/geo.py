"""Sentinel — géographie malienne.

L'application ne travaille que sur le Mali : 19 régions + le district de Bamako.
Les noms sont canoniques, avec les alias fréquents (sans accent, anglais, etc.).
"""
from __future__ import annotations

import unicodedata

# (nom affiché, chef-lieu / précision)
REGIONS_MALI: list[tuple[str, str]] = [
    ("Bamako", "District de Bamako"),
    ("Kayes", "Kayes"),
    ("Koulikoro", "Koulikoro"),
    ("Sikasso", "Sikasso"),
    ("Ségou", "Ségou"),
    ("Mopti", "Mopti"),
    ("Tombouctou", "Tombouctou"),
    ("Gao", "Gao"),
    ("Kidal", "Kidal"),
    ("Taoudénit", "Taoudéni"),
    ("Ménaka", "Ménaka"),
    ("Nioro", "Nioro du Sahel"),
    ("Kita", "Kita"),
    ("Dioïla", "Dioïla"),
    ("Nara", "Nara"),
    ("Bougouni", "Bougouni"),
    ("Koutiala", "Koutiala"),
    ("San", "San"),
    ("Douentza", "Douentza"),
    ("Bandiagara", "Bandiagara"),
]

REGION_NAMES = [name for name, _ in REGIONS_MALI]
DEFAULT_REGION = "Bamako"


def fold(value) -> str:
    text = str(value or "").replace("’", "'").replace("‘", "'").strip().lower()
    text = unicodedata.normalize("NFKD", text)
    text = "".join(char for char in text if not unicodedata.combining(char))
    return " ".join(text.split())


_ALIASES: dict[str, str] = {}
for _name, _capital in REGIONS_MALI:
    _ALIASES[fold(_name)] = _name
    _ALIASES[fold(_capital)] = _name

_ALIASES.update(
    {
        "bamako district": "Bamako",
        "district de bamako": "Bamako",
        "district bamako": "Bamako",
        "nioro du sahel": "Nioro",
        "nioro du sahel region": "Nioro",
        "taoudeni": "Taoudénit",
        "taoudenit": "Taoudénit",
        "taoudenni": "Taoudénit",
        "menaka": "Ménaka",
        "segou": "Ségou",
        "dioila": "Dioïla",
        "bandiagara": "Bandiagara",
        "mopti region": "Mopti",
        "kayes region": "Kayes",
        "koulikoro region": "Koulikoro",
        "sikasso region": "Sikasso",
        "segou region": "Ségou",
        "tombouctou region": "Tombouctou",
        "gao region": "Gao",
        "kidal region": "Kidal",
    }
)

# Un fichier qui contient simplement « Mali » ne précise pas la région.
_NATIONAL = {"mali", "ml", "mli", "republique du mali", "république du mali"}


def normalize_region(value, default: str | None = None) -> str | None:
    """Renvoie la région canonique, `default` si vide, None si inconnue."""
    key = fold(value)
    if not key:
        return default
    if key in _NATIONAL:
        return DEFAULT_REGION
    return _ALIASES.get(key, default)


def clean_region(value, default: str = DEFAULT_REGION) -> str:
    """Région canonique avec repli sur Bamako (jamais d'exception)."""
    return normalize_region(value, default=default) or default


def is_region(value) -> bool:
    return normalize_region(value) in REGION_NAMES


def region_options() -> list[dict]:
    return [{"name": name, "capital": capital} for name, capital in REGIONS_MALI]
