# Sentinel — Détection des transactions financières suspectes

Application web + API : score de risque 0-100 (règles métier + Random Forest + Isolation Forest).

## Lancer en local
```bash
pip install -r requirements.txt
python train.py                      # crée model/sentinel.joblib
uvicorn app.main:app --reload        # http://localhost:8000  (docs API : /docs)
```

## Déployer (lien public)
1. `git init && git add . && git commit -m "Sentinel"` puis pousser sur un dépôt GitHub.
2. Sur https://render.com : **New > Blueprint** (ou Web Service), choisir le dépôt.
   Le fichier `render.yaml` et le `Dockerfile` configurent tout (le modèle est entraîné au build).
3. Render donne une URL publique `https://sentinel-xxxx.onrender.com` : interface + API.

## Notes
- Les données d'entraînement sont simulées. Pour du réel, remplacer `make_data()` dans `train.py`
  par le jeu Kaggle « Credit Card Fraud Detection » et évaluer rappel / précision / AUC-PR.
- Le plan gratuit de Render met le service en veille après inactivité (premier chargement lent).
