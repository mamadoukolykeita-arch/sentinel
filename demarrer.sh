#!/usr/bin/env bash
# Sentinel — installation et lancement en une commande (macOS / Linux).
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON:-python3}"
command -v "$PY" >/dev/null 2>&1 || {
  echo "Python 3 est requis : https://www.python.org/downloads/"
  exit 1
}

if [ ! -d .venv ]; then
  echo "→ Création de l'environnement virtuel…"
  "$PY" -m venv .venv
fi
# shellcheck disable=SC1091
. .venv/bin/activate

echo "→ Installation des dépendances…"
python -m pip install --quiet --upgrade pip
pip install --quiet -r requirements.txt

if [ ! -f model/sentinel.joblib ]; then
  echo "→ Entraînement du modèle…"
  python train.py
fi

echo ""
echo "  Sentinel : http://localhost:8000"
echo "  API docs : http://localhost:8000/docs"
echo "  (Ctrl+C pour arrêter)"
echo ""
python -m uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
