"""Tests des clients, des transactions, des réalisations et de l'import CSV."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app


@pytest.fixture()
def client():
    with db.connect() as conn:
        conn.execute("DELETE FROM transactions")
        conn.execute("DELETE FROM realisations")
        conn.execute("DELETE FROM imports")
        conn.execute("DELETE FROM clients")
    with TestClient(app) as test_client:
        yield test_client


def _create_client(client, **overrides):
    payload = {
        "first_name": "Aminata",
        "last_name": "Diarra",
        "position": "Directrice financière",
        "company": "Sahel Agro",
        "salary": 1_850_000,
        "phone": "+223 70 12 34 56",
        "email": "aminata@example.com",
        "region": "Ségou",
        "city": "Ségou",
        "hired_at": "2022-03-01",
        "notes": "Cliente historique",
    }
    payload.update(overrides)
    response = client.post("/api/clients", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_regions_mali(client):
    response = client.get("/api/regions")
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 20
    names = [r["name"] for r in body["regions"]]
    assert "Bamako" in names
    assert "Ségou" in names
    assert "Kayes" in names
    assert all("France" not in n for n in names)


def test_client_crud_transaction_et_realisation(client):
    created = _create_client(client)
    client_id = created["client"]["id"]
    assert created["client"]["region"] == "Ségou"
    assert created["client"]["country"] == "Mali"

    listing = client.get("/api/clients", params={"q": "Aminata"}).json()
    assert listing["count"] == 1

    detail = client.get(f"/api/clients/{client_id}").json()
    assert detail["client"]["region"] == "Ségou"
    # Un profil sans transaction a un score provisoire (confiance faible).
    assert detail["profile"]["risk_score"] <= 30
    assert detail["profile"]["metrics"]["tx_count"] == 0
    assert detail["profile"]["confidence_label"] == "Faible"

    tx = client.post(
        f"/api/clients/{client_id}/transactions",
        json={
            "amount": 7_500_000,
            "direction": "out",
            "region": "Gao",
            "hour": 2,
            "category": "transfert",
            "description": "Transfert urgent",
            "new_beneficiary": True,
            "new_device": True,
            "tx_last_hour": 6,
        },
    )
    assert tx.status_code == 201, tx.text
    body = tx.json()
    assert body["created"] is True
    assert body["transaction"]["region"] == "Gao"
    assert body["transaction"]["score"] >= 35
    assert body["transaction"]["level"] in {"Suspecte", "Critique"}

    detail = client.get(f"/api/clients/{client_id}").json()
    assert detail["profile"]["metrics"]["tx_count"] == 1
    assert detail["transactions"][0]["region"] == "Gao"

    realisation = client.post(
        f"/api/clients/{client_id}/realisations",
        json={
            "label": "Achat véhicule",
            "category": "mobilité",
            "amount": 4_500_000,
            "status": "realise",
            "achieved_at": "2026-09-12",
        },
    )
    assert realisation.status_code == 201, realisation.text
    assert realisation.json()["created"] is True

    detail = client.get(f"/api/clients/{client_id}").json()
    assert detail["profile"]["metrics"]["realisations_total"] == 4_500_000

    update = client.put(f"/api/clients/{client_id}", json={"region": "Bamako", "salary": 2_000_000})
    assert update.status_code == 200, update.text
    assert update.json()["client"]["region"] == "Bamako"
    assert update.json()["client"]["salary"] == 2_000_000

    dashboard = client.get("/api/dashboard").json()
    assert dashboard["clients"]["count"] == 1
    assert dashboard["transactions"]["tx_count"] == 1
    assert dashboard["regions"][0]["name"] == "Gao"

    deleted = client.delete(f"/api/clients/{client_id}")
    assert deleted.status_code == 200
    assert client.get(f"/api/clients/{client_id}").status_code == 404


def test_import_clients_apercu_puis_import(client):
    content = (
        "prenom;nom;poste;entreprise;salaire;telephone;email;region;ville\n"
        "Aminata;Diarra;Directrice;Sahel Agro;1 850 000;+223 70 12 34 56;"
        "aminata@example.com;Ségou;Ségou\n"
        "Moussa;Keïta;Ingénieur;Tech Bamako;1250000;+223 76 98 76 54;"
        "moussa@example.com;Bamako;Bamako\n"
    )
    preview = client.post(
        "/api/import",
        json={"content": content, "filename": "clients.csv", "kind": "auto", "dry_run": True},
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["kind"] == "clients"
    assert body["created"] == 2
    assert body["dry_run"] is True
    assert client.get("/api/clients").json()["count"] == 0

    imported = client.post(
        "/api/import",
        json={"content": content, "filename": "clients.csv", "kind": "auto", "dry_run": False},
    )
    assert imported.status_code == 200, imported.text
    body = imported.json()
    assert body["created"] == 2
    assert body["errors"] == 0

    clients = client.get("/api/clients").json()["clients"]
    regions = {c["first_name"]: c["region"] for c in clients}
    assert regions == {"Aminata": "Ségou", "Moussa": "Bamako"}

    again = client.post(
        "/api/import",
        json={"content": content, "filename": "clients.csv", "kind": "clients", "dry_run": False},
    ).json()
    assert again["created"] == 0
    assert again["skipped"] == 2

    history = client.get("/api/imports").json()["imports"]
    assert history[0]["created"] == 0  # ré-import : aucun doublon créé
    first_import = next(item for item in history if item["created"] == 2)
    assert first_import["kind"] == "clients"


def test_import_transactions_et_doublons(client):
    _create_client(client)

    content = (
        "date;client;montant;sens;categorie;description;region;heure;"
        "nouveau_beneficiaire;nouvel_appareil;transactions_derniere_heure\n"
        "2026-11-04;Aminata Diarra;75000;sortie;courses;Marché;Bamako;10;non;non;1\n"
        "2026-11-05;Aminata Diarra;7500000;sortie;transfert;Suspect;Gao;2;oui;oui;6\n"
    )
    result = client.post(
        "/api/import",
        json={"content": content, "filename": "transactions.csv", "kind": "auto"},
    )
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["kind"] == "transactions"
    assert body["created"] == 2
    assert body["errors"] == 0
    assert body["preview"][1]["region"] == "Gao"

    ledger = client.get("/api/ledger").json()
    assert ledger["count"] == 2
    risky = [t for t in ledger["transactions"] if t["region"] == "Gao"][0]
    assert risky["score"] >= 35
    assert risky["level"] in {"Suspecte", "Critique"}

    duplicate = client.post(
        "/api/import",
        json={"content": content, "filename": "transactions.csv", "kind": "transactions"},
    ).json()
    assert duplicate["created"] == 0
    assert duplicate["skipped"] == 2


def test_import_realisations(client):
    _create_client(client)
    content = (
        "date;client;realisation;categorie;montant;statut;notes\n"
        "2026-09-12;Aminata Diarra;Achat véhicule;mobilité;4500000;réalisé;Voiture\n"
    )
    result = client.post(
        "/api/import",
        json={"content": content, "filename": "realisations.csv", "kind": "auto"},
    )
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["kind"] == "realisations"
    assert body["created"] == 1

    client_id = client.get("/api/clients").json()["clients"][0]["id"]
    detail = client.get(f"/api/clients/{client_id}").json()
    assert detail["realisations"][0]["label"] == "Achat véhicule"


def test_import_refuse_fichier_sans_colonne_utile(client):
    response = client.post(
        "/api/import",
        json={"content": "foo;bar\n1;2\n", "filename": "x.csv", "kind": "auto"},
    )
    assert response.status_code in {400, 422}


def test_transaction_invalide_region_inconnue_consideree_bamako(client):
    created = _create_client(client)
    client_id = created["client"]["id"]
    response = client.post(
        f"/api/clients/{client_id}/transactions",
        json={"amount": 1000, "region": "Paris", "hour": 12},
    )
    assert response.status_code == 201, response.text
    assert response.json()["transaction"]["region"] == "Bamako"
