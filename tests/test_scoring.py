"""Tests unitaires des règles métier et de normalisation des pays."""
import pytest

from app.scoring import (
    advice,
    country_risk,
    decision,
    level,
    normalize_country,
    rules_breakdown,
    rules_score,
)


@pytest.mark.parametrize(
    "value,expected",
    [
        ("Mali", "Mali"),
        ("ML", "Mali"),
        ("senegal", "Sénégal"),
        ("SN", "Sénégal"),
        ("cote d'ivoire", "Côte d’Ivoire"),
        ("CIV", "Côte d’Ivoire"),
        ("FR", "France"),
        ("dubai", "Dubaï"),
        ("AE", "Dubaï"),
        ("Pays sous surveillance", "Pays sous surveillance"),
        ("  ÉMIRATS ARABES UNIS ", "Dubaï"),
    ],
)
def test_normalize_country(value, expected):
    assert normalize_country(value) == expected


def test_normalize_country_inconnu():
    with pytest.raises(ValueError):
        normalize_country("Atlantide")


def test_country_risk():
    assert country_risk("Mali") == 0
    assert country_risk("France") == 1
    assert country_risk("Pays sous surveillance") == 2


def test_rules_score_neutre():
    score, reasons = rules_score(75_000, 14, "Mali", False, False, 1)
    assert score == 0
    assert reasons == []


def test_rules_score_critique():
    score, reasons = rules_score(7_500_000, 3, "Pays sous surveillance", True, True, 5)
    assert score == 100
    assert len(reasons) == 6


def test_rules_breakdown_plafonne():
    factors, score = rules_breakdown(9_000_000, 2, "Pays sous surveillance", True, True, 6)
    assert score == 100
    assert sum(p for _, p in factors) == 120


@pytest.mark.parametrize(
    "score,expected",
    [(0, "Normale"), (34.9, "Normale"), (35, "Suspecte"), (64.9, "Suspecte"), (65, "Critique")],
)
def test_level(score, expected):
    assert level(score) == expected


def test_advice_et_decision():
    assert decision("Critique") == "block"
    assert decision("Suspecte") == "review"
    assert decision("Normale") == "allow"
    assert "Bloquer" in advice("Critique")
