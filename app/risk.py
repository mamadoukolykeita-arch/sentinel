"""Score de risque d'un client : santé financière + risque de fraude.

Le score est volontairement explicable : chaque facteur est listé avec une tonalité
(good/bad/neutral) et les métriques sont exposées pour l'analyste.
"""
from __future__ import annotations

from .scoring import decision, level


def _clamp(v: float, lo: float = 0, hi: float = 100) -> float:
    return max(lo, min(hi, v))


def _month_keys(txs: list[dict]) -> set[str]:
    return {str(t.get("occurred_at") or "")[:7] for t in txs if t.get("occurred_at")}


def compute_profile(
    client: dict,
    txs: list[dict],
    realisations: list[dict],
    scored: list[dict] | None = None,
) -> dict:
    """Calcule les métriques, la santé financière et le risque global du client.

    `scored` est aligné sur `txs` et contient {score, level} pour chaque transaction.
    Les revenus (direction='in') ne sont pas utilisés pour le risque de fraude.
    """
    scored = scored or []
    salary = float(client.get("salary") or 0)
    months = max(1, len(_month_keys(txs)))
    income_total = sum(float(t["amount"]) for t in txs if t["direction"] == "in")
    expense_total = sum(float(t["amount"]) for t in txs if t["direction"] == "out")
    monthly_income_tx = income_total / months
    monthly_expenses = expense_total / months
    income_reference = max(salary, monthly_income_tx)
    balance = income_reference - monthly_expenses
    savings_rate = balance / income_reference if income_reference > 0 else 0.0
    if income_reference > 0:
        expense_ratio = monthly_expenses / income_reference
    else:
        expense_ratio = 2.0 if monthly_expenses > 0 else 0.0

    realised = [r for r in realisations if r.get("status") == "realise"]
    realisations_total = sum(float(r.get("amount") or 0) for r in realised)
    realisations_months = realisations_total / income_reference if income_reference > 0 else 0.0

    out_scored = [s for s, t in zip(scored, txs) if t["direction"] == "out"]
    out_scores = [float(s.get("score") or 0) for s in out_scored]
    alerts = sum(1 for s in out_scored if s.get("level") != "Normale")
    critical = sum(1 for s in out_scored if s.get("level") == "Critique")
    avg_tx = sum(out_scores) / len(out_scores) if out_scores else 0.0
    max_tx = max(out_scores) if out_scores else 0.0
    fraud_risk = min(100.0, 0.6 * avg_tx + 0.4 * max_tx + 4 * critical) if out_scores else 0.0

    fields = [
        bool(client.get("position")),
        bool(client.get("company")),
        salary > 0,
        bool(client.get("phone")),
        bool(client.get("email")),
        bool(client.get("region")),
        bool(client.get("hired_at")),
    ]
    completeness = sum(fields) / len(fields)
    has_data = len(txs) > 0

    health = 50.0
    factors: list[dict] = []

    if has_data:
        if savings_rate >= 0.30:
            health += 25
            factors.append({"label": f"Épargne solide : {savings_rate * 100:.0f} % du revenu", "tone": "good"})
        elif savings_rate >= 0.15:
            health += 15
            factors.append({"label": f"Épargne correcte : {savings_rate * 100:.0f} % du revenu", "tone": "good"})
        elif savings_rate >= 0:
            factors.append({"label": "Budget équilibré, sans marge d'épargne", "tone": "neutral"})
        else:
            health -= 30
            factors.append({"label": f"Dépenses supérieures au revenu ({savings_rate * 100:.0f} %)", "tone": "bad"})

        if expense_ratio <= 0.50:
            health += 15
            factors.append({"label": f"Dépenses maîtrisées ({expense_ratio * 100:.0f} % du revenu)", "tone": "good"})
        elif expense_ratio <= 0.70:
            health += 8
            factors.append({"label": f"Dépenses modérées ({expense_ratio * 100:.0f} % du revenu)", "tone": "good"})
        elif expense_ratio <= 0.90:
            health -= 10
            factors.append({"label": f"Dépenses élevées ({expense_ratio * 100:.0f} % du revenu)", "tone": "bad"})
        else:
            health -= 25
            factors.append({"label": f"Dépenses critiques ({expense_ratio * 100:.0f} % du revenu)", "tone": "bad"})
    else:
        factors.append({"label": "Aucune transaction importée : score provisoire", "tone": "neutral"})

    if critical:
        health -= min(24, 8 * critical)
        factors.append({"label": f"{critical} transaction(s) critique(s)", "tone": "bad"})
    elif alerts:
        health -= min(10, 2 * alerts)
        factors.append({"label": f"{alerts} transaction(s) à vérifier", "tone": "bad"})

    if realisations_months >= 6:
        health += 10
        factors.append({"label": f"Réalisations équivalentes à {realisations_months:.1f} mois de revenu", "tone": "good"})
    elif realisations_months >= 3:
        health += 6
        factors.append({"label": f"Réalisations équivalentes à {realisations_months:.1f} mois de revenu", "tone": "good"})
    elif realisations_months >= 1:
        health += 3
        factors.append({"label": "Premières réalisations enregistrées", "tone": "good"})

    health += round(completeness * 8)
    if completeness < 0.7:
        factors.append({"label": f"Profil incomplet ({completeness * 100:.0f} %)", "tone": "neutral"})
    health = _clamp(health)
    if not has_data:
        health = min(health, 70.0)

    risk_score = _clamp(0.6 * fraud_risk + 0.4 * (100 - health))
    confidence = _clamp(15 + (35 if has_data else 0) + 20 * completeness + 30 * min(len(txs), 10) / 10)
    lvl = level(risk_score)

    metrics = {
        "salary": round(salary, 2),
        "period_months": months,
        "income_total": round(income_total, 2),
        "expenses_total": round(expense_total, 2),
        "monthly_income": round(monthly_income_tx, 2),
        "monthly_expenses": round(monthly_expenses, 2),
        "balance": round(balance, 2),
        "savings_rate": round(savings_rate, 4),
        "expense_ratio": round(expense_ratio, 4),
        "realisations_total": round(realisations_total, 2),
        "realisations_months": round(realisations_months, 2),
        "tx_count": len(txs),
        "out_tx_count": len(out_scored),
        "alerts": alerts,
        "critical": critical,
        "avg_tx_score": round(avg_tx, 1),
        "max_tx_score": round(max_tx, 1),
        "completeness": round(completeness, 2),
    }
    return {
        "metrics": metrics,
        "financial_health": round(health, 1),
        "fraud_risk": round(fraud_risk, 1),
        "risk_score": round(risk_score, 1),
        "level": lvl,
        "decision": decision(lvl),
        "confidence": round(confidence, 1),
        "confidence_label": "Élevée" if confidence >= 75 else "Moyenne" if confidence >= 45 else "Faible",
        "factors": factors,
    }
