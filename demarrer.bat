@echo off
rem Sentinel - installation et lancement (Windows)
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo Python 3 est requis : https://www.python.org/downloads/
  pause
  exit /b 1
)
if not exist .venv (
  echo Creation de l'environnement virtuel...
  python -m venv .venv
)
call .venv\Scripts\activate.bat
echo Installation des dependances...
python -m pip install --quiet --upgrade pip
pip install --quiet -r requirements.txt
if not exist model\sentinel.joblib (
  echo Entrainement du modele...
  python train.py
)
echo.
echo   Sentinel : http://localhost:8000
echo   API docs : http://localhost:8000/docs
echo.
start "" http://localhost:8000
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
pause
