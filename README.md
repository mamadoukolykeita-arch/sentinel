# Sentinel — Détection des transactions financières suspectes

Application web + API qui note chaque transaction de **0 à 100** et explique sa décision :
règles métier auditables + **Random Forest** + **Isolation Forest** (scikit-learn).

> Projet de démonstration : les données affichées sont simulées. Une mise en production réelle
> exige un jeu de données labellisé, une validation métier et un audit de conformité.

## Liens

| Quoi | Adresse |
|---|---|
| Application complète (Machine Learning) | [Déployer sur Render en 1 clic](https://render.com/deploy?repo=https://github.com/mamadoukolykeita-arch/sentinel) — Render génère l'URL permanente |
| Démo statique (GitHub Pages, règles locales) | https://mamadoukolykeita-arch.github.io/sentinel/ |
| Code source | https://github.com/mamadoukolykeita-arch/sentinel |
| Documentation API (Swagger) | `<URL-de-l'app>/docs` |

> Pour un lien public **immédiat** sans compte, voir la section
> [« Lien public temporaire »](DEPLOIEMENT.md#b-lien-public-immédiat-sans-compte-temporaire).

## Fonctionnalités

- **Score de risque 0-100** avec niveau `Normale` / `Suspecte` / `Critique` et décision `allow` / `review` / `block`.
- **Explication** : chaque point du score est justifié (montant, heure, pays, bénéficiaire, appareil, vélocité, anomalie).
- **Tableau de bord temps réel** : KPI, courbe de risque, répartition, alertes par heure, flux live.
- **Simulateur** avec 3 scénarios prêts à l'emploi.
- **Import CSV** (jusqu'à 5 000 lignes) : scoring en lot, résumé, export des résultats.
- **Mode démo hors ligne** : si l'API n'est pas joignable, l'interface continue avec les règles locales.
- **API REST** documentée, versionnée (`/api` et `/api/v1`), validation stricte des entrées.
- **Tests** (32), **Docker** non-root, **déploiement Render** en un clic.

## Démarrage rapide

### macOS / Linux
```bash
cd sentinel-projet
./demarrer.sh
```

### Windows
Double-cliquer sur `demarrer.bat`.

### Manuellement
```bash
python3 -m venv .venv && source .venv/bin/activate   # Windows : .venv\Scripts\activate
pip install -r requirements.txt
python train.py                  # crée model/sentinel.joblib (~3,5 Mo)
uvicorn app.main:app --reload --port 8000
```

- Interface : http://localhost:8000
- API Swagger : http://localhost:8000/docs
- Santé : http://localhost:8000/api/health

### Tests
```bash
pip install -r requirements-dev.txt
pytest -q
```

La CI GitHub Actions est prête dans `ci/ci.yml`. Pour l'activer (le jeton GitHub doit avoir le
scope `workflow`) :
```bash
gh auth refresh -s workflow
mkdir -p .github/workflows && cp ci/ci.yml .github/workflows/ci.yml
git add .github && git commit -m "Active la CI" && git push
```

## Tester l'application

### 1. Depuis l'interface
| Scénario | Montant | Heure | Pays | Indices | Attendu |
|---|---|---|---|---|---|
| Paiement courant | 75 000 | 14 h | Mali | — | **Normale**, décision *allow* |
| Virement inhabituel | 1 800 000 | 22 h | France | nouveau bénéficiaire | **Suspecte**, *review* |
| Fraude probable | 7 500 000 | 3 h | Pays sous surveillance | nouveau bénéf. + appareil + 5 tx/h | **Critique**, *block* |

Aller dans **Analyser**, cliquer sur un des trois boutons de scénario, puis **Analyser le risque**.

### 2. En ligne de commande
```bash
# Santé
curl https://VOTRE-URL/api/health

# Transaction normale
curl -X POST https://VOTRE-URL/api/predict \
  -H "Content-Type: application/json" \
  -d '{"amount":75000,"hour":14,"country":"Mali"}'

# Fraude probable
curl -X POST https://VOTRE-URL/api/predict \
  -H "Content-Type: application/json" \
  -d '{"amount":7500000,"hour":3,"country":"Pays sous surveillance",
       "new_beneficiary":true,"new_device":true,"tx_last_hour":5}'
```

### 3. Import CSV
Dans l'onglet **Import CSV** : bouton **Essayer un exemple**, ou déposer un fichier avec les colonnes :

```csv
transaction_id,client,amount,hour,country,new_beneficiary,new_device,tx_last_hour
TX-1,Aminata Diarra,75000,14,Mali,false,false,1
TX-2,Moussa Keïta,1800000,22,France,true,false,2
TX-3,Fatoumata Sow,7500000,3,Pays sous surveillance,true,true,5
```

`transaction_id`, `client` et `label` sont facultatifs. Les alias français (`montant`, `heure`, `pays`…)
et les codes ISO (`ML`, `SN`, `CI`, `FR`, `AE`) sont acceptés.

## API

| Méthode | Chemin | Description |
|---|---|---|
| `GET` | `/api/health` | État du service, version du modèle, uptime |
| `GET` | `/api/model` | Fiche modèle : métriques, features, pondérations |
| `POST` | `/api/predict` | Score d'une transaction |
| `POST` | `/api/predict/batch` | Score d'un lot (1 à 5 000 transactions) |
| `GET` | `/api/transactions?n=60&seed=7` | Flux de démonstration déjà scoré |
| `GET` | `/docs` | Swagger interactif |

Exemple de réponse :

```json
{
  "transaction_id": "TX-42",
  "score": 100.0,
  "level": "Critique",
  "decision": "block",
  "rules_score": 100,
  "ml_probability": 0.998,
  "anomaly": true,
  "factors": [{"label": "Montant très élevé", "points": 35}],
  "breakdown": {"rules": 50.0, "ml": 49.9, "anomaly": 5.0},
  "recommendation": "Bloquer et contacter le client."
}
```

## Comment le score est calculé

```
score = 0,5 × score_règles  +  0,5 × (probabilité_RandomForest × 100)  +  5 si anomalie
score = min(score, 100)
```

Règles métier : montant > 5 M (+35) ou > 1 M (+25), heure ≤ 5 (+15), pays à risque (+25),
pays hors zone (+10), nouveau bénéficiaire (+15), nouvel appareil (+10), > 3 tx/h (+20).
Seuils : `< 35` normale, `35–64` suspecte, `≥ 65` critique.

## Structure

```
app/
  main.py        API FastAPI, validation, batch, middlewares, métadonnées modèle
  scoring.py     règles métier, normalisation des pays, seuils
static/
  index.html     interface (aucune dépendance externe)
model/           modèle entraîné (non versionné, reconstruit au build)
tests/           32 tests (API + règles)
ci/ci.yml        workflow GitHub Actions prêt à activer
train.py         entraînement RF + Isolation Forest, métriques, export compressé
Dockerfile       image de production non-root, entraînement au build
render.yaml      blueprint Render (plan gratuit)
DEPLOIEMENT.md   procédure détaillée + dépannage
```

## Réentraîner sur des données réelles

Le CSV doit contenir : `amount,hour,country,new_beneficiary,new_device,tx_last_hour,label`.

```bash
python train.py --data mes_transactions.csv --trees 200 --max-depth 16
```

Puis relancer l'API. Les métriques (AUC-PR, ROC-AUC, précision, rappel, F1, matrice de confusion)
sont affichées et exposées dans `/api/model`.

## Limites et prochaines étapes

- **Données simulées** : remplacer par un jeu réel labellisé (ex. Kaggle *Credit Card Fraud Detection*)
  et valider le rappel sur les fraudes rares.
- **Double comptage règles/modèle** : le modèle est entraîné sur des labels dérivés des règles.
  En production, réentraîner sur des labels observés, puis calibrer les probabilités
  (`CalibratedClassifierCV`) et choisir les seuils selon le coût des faux positifs/négatifs.
- **Sécurité** : ajouter authentification (clé API / OAuth), limitation de débit, journalisation
  persistante, base de données et gestion du cycle de vie du modèle avant tout usage réel.
- **Supervision** : suivre la dérive des données, les taux de faux positifs et l'équité entre pays.
- **Front** : service worker pour un vrai mode hors ligne, i18n, export PDF.

## Licence

Projet pédagogique — réutilisation libre avec mention.
