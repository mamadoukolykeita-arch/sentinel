"""Tests de l'API FastAPI."""
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health():
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["model_version"]


def test_model_card():
    r = client.get("/api/model")
    assert r.status_code == 200
    body = r.json()
    assert "amount" in body["features"]
    assert "auc_pr" in body["metrics"]
    assert body["weights"]["rules"] == 0.5


def test_predict_normal():
    r = client.post(
        "/api/predict",
        json={"amount": 75_000, "hour": 14, "country": "Mali",
              "new_beneficiary": False, "new_device": False, "tx_last_hour": 1},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["level"] == "Normale"
    assert body["decision"] == "allow"
    assert 0 <= body["score"] <= 100


def test_predict_fraude():
    r = client.post(
        "/api/predict",
        json={"amount": 7_500_000, "hour": 3, "country": "Pays sous surveillance",
              "new_beneficiary": True, "new_device": True, "tx_last_hour": 5},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["level"] == "Critique"
    assert body["decision"] == "block"
    assert body["score"] >= 65
    assert body["anomaly"] in (True, False)
    assert body["factors"]


def test_predict_alias_pays_et_champs_echo():
    r = client.post(
        "/api/predict",
        json={"amount": 1000, "hour": 12, "country": "CI",
              "transaction_id": "TX-TEST", "client": "Awa"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["country"] == "Côte d’Ivoire"
    assert body["transaction_id"] == "TX-TEST"
    assert body["client"] == "Awa"


def test_predict_validation():
    assert client.post("/api/predict", json={"amount": -5, "hour": 12}).status_code == 422
    assert client.post("/api/predict", json={"amount": 5, "hour": 24}).status_code == 422
    assert client.post("/api/predict", json={"amount": 5, "hour": 12, "country": "X"}).status_code == 422


def test_predict_batch():
    r = client.post(
        "/api/predict/batch",
        json={"transactions": [
            {"amount": 75_000, "hour": 14, "country": "Mali"},
            {"amount": 9_000_000, "hour": 2, "country": "AE",
             "new_beneficiary": True, "new_device": True, "tx_last_hour": 6},
        ]},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["count"] == 2
    assert body["summary"]["critical"] >= 1
    assert body["results"][0]["level"] == "Normale"


def test_predict_batch_vide():
    assert client.post("/api/predict/batch", json={"transactions": []}).status_code == 422


def test_transactions_deterministes():
    a = client.get("/api/transactions?n=10&seed=42").json()
    b = client.get("/api/transactions?n=10&seed=42").json()
    assert len(a) == 10
    assert a == b
    assert a[0]["transaction_id"].startswith("TX-")


def test_index_et_alias_v1():
    assert client.get("/").status_code == 200
    assert "Sentinel" in client.get("/").text
    assert client.post("/api/v1/predict", json={"amount": 1000, "hour": 12}).status_code == 200
