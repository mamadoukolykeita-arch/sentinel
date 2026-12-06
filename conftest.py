"""Prépare le modèle et une base isolée avant les tests."""
import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent
MODEL = ROOT / "model" / "sentinel.joblib"

if not MODEL.exists():
    subprocess.run(
        [sys.executable, str(ROOT / "train.py"), "--trees", "60"],
        check=True,
        cwd=ROOT,
    )

os.environ.setdefault("MODEL_PATH", str(MODEL))
# Les tests ne doivent jamais toucher la base réelle de l'application.
os.environ["DATABASE_PATH"] = str(
    pathlib.Path(tempfile.mkdtemp(prefix="sentinel-tests-")) / "sentinel.db"
)
os.environ["SEED_DEMO"] = "0"
