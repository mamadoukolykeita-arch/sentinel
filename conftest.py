"""Prépare le modèle avant les tests (entraînement rapide si absent)."""
import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent
MODEL = ROOT / "model" / "sentinel.joblib"

if not MODEL.exists():
    subprocess.run(
        [sys.executable, str(ROOT / "train.py"), "--trees", "60"],
        check=True,
        cwd=ROOT,
    )

os.environ.setdefault("MODEL_PATH", str(MODEL))
