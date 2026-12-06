# Sentinel — Gestion clients & détection de fraude (Mali)

Application web + API pour gérer des **clients**, leurs **salaires**, leurs **transactions**
(revenus et dépenses) et leurs **réalisations**, avec une **détection de fraude conservée** :
règles métier auditables + **Random Forest** + **Isolation Forest** (scikit-learn).

L'application est limitée aux **régions du Mali** (19 régions + district de Bamako).
La base démarre **vide** : aucun faux client, aucune donnée inventée, aucun rafraîchissement
automatique. Les compteurs restent à 0 tant que vous n'ajoutez rien.

## Liens

| Quoi | Adresse |
|---|---|
| Application complète (API + base SQLite) | [Déployer sur Render](https://render.com/deploy?repo=https://github.com/mamadoukolykeita-arch/sentinel) — Render génère l'URL permanente |
| Démo statique (GitHub Pages, lecture seule) | https://mamadoukolykeita-arch.github.io/sentinel/ |
| Code source | https://github.com/mamadoukolykeita-arch/sentinel |
| Documentation API (Swagger) | `<URL-de-l'app>/docs` |

> Le lien public **immédiat** (tunnel Cloudflare) est décrit dans
> [DEPLOIEMENT.md](DEPLOIEMENT.md#b-lien-public-immédiat-sans-compte-temporaire).

## Fonctionnalités

- **Fiches clients** : prénom, nom, poste, entreprise, salaire, téléphone, e-mail, région,
  ville, date d'embauche, notes.
- **Transactions** : entrées/sorties, catégorie, description, région, heure, bénéficiaire
  et appareil nouveaux, vélocité. Chaque transaction est **scorée immédiatement**.
- **Réalisations** : achat véhicule, création d'entreprise, ouverture de boutique, etc.
- **Profil de risque par client** : score 0-100, santé financière, facteurs explicatifs,
  indicateurs (revenus, dépenses, épargne estimée, alertes).
- **Tableau de bord** : KPI, dernières transactions, clients à surveiller, activité par région,
  historique des imports. **Aucun rafraîchissement automatique** : bouton **Actualiser**.
- **Import CSV guidé** : détection automatique du type, aperçu avant enregistrement,
  colonnes reconnues, erreurs ligne par ligne, doublons ignorés.
- **Simulateur de fraude** : 3 scénarios prêts à l'emploi + explication détaillée du score.
- **Exports** : clients, transactions, réalisations, sauvegarde ZIP.
- **API REST** documentée, versionnée (`/api` et `/api/v1`), validation stricte.
- **39 tests**, **Docker** non-root, **déploiement Render** en un clic.

## Régions acceptées

Bamako, Kayes, Koulikoro, Sikasso, Ségou, Mopti, Tombouctou, Gao, Kidal, Taoudénit, Ménaka,
Nioro, Kita, Dioïla, Nara, Bougouni, Koutiala, San, Douentza, Bandiagara.

Une région inconnue (ou un ancien champ « pays ») est ramenée sur **Bamako**, avec un
avertissement dans l'import. Le modèle de fraude continue de recevoir `country = "Mali"` :
les scores et les tests existants ne sont pas modifiés.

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
python train.py                                      # crée model/sentinel.joblib (~3,5 Mo)
uvicorn app.main:app --reload --port 8000
```

- Interface : http://localhost:8000
- API Swagger : http://localhost:8000/docs
- Santé : http://localhost:8000/api/health

La base est créée dans `data/sentinel.db`. Pour repartir de zéro, supprimez ce fichier
(ou définissez `DATABASE_PATH` vers un autre chemin) puis relancez l'application.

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

## Utiliser l'application

### 1. Créer un client
Onglet **Clients** → **Nouveau client**. Renseignez au minimum le prénom, le nom et la région.
La fiche affiche ensuite le salaire, les coordonnées, le profil de risque, les transactions et
les réalisations du client.

### 2. Ajouter une transaction
Depuis la fiche client (**+ Transaction**) ou l'onglet **Transactions**.
Le score va de 0 à 100 :

| Score | Niveau | Décision |
|---|---|---|
| `< 35` | Normale | `allow` |
| `35 – 64` | Suspecte | `review` |
| `≥ 65` | Critique | `block` |

### 3. Importer un CSV
Onglet **Import CSV** :

1. Choisissez le type (ou **Détection automatique**).
2. Déposez le fichier ou collez son contenu.
3. Cliquez sur **Analyser le fichier** : un **aperçu** s'affiche, rien n'est encore enregistré.
4. Vérifiez les colonnes reconnues, les lignes prêtes et les erreurs.
5. Cliquez sur **Confirmer l'import**.

Les doublons sont ignorés automatiquement (ré-importer le même fichier ne crée rien).

#### Modèle clients
```csv
prenom,nom,poste,entreprise,salaire,telephone,email,region,ville,date_embauche,notes
Aminata,Diarra,Directrice financière,Sahel Agro,1850000,+223 70 12 34 56,aminata@example.com,Bamako,Bamako,2022-03-01,Cliente historique
Moussa,Keïta,Ingénieur logiciel,Tech Bamako,1250000,+223 76 98 76 54,moussa@example.com,Bamako,Bamako,2023-09-15,
Fatoumata,Sow,Commerçante,Sow Distribution,780000,+223 77 12 34 56,fatoumata@example.com,Sikasso,Sikasso,2021-06-10,
```

#### Modèle transactions
```csv
date,client,montant,sens,categorie,description,region,heure,nouveau_beneficiaire,nouvel_appareil,transactions_derniere_heure
2026-11-04,Aminata Diarra,75000,sortie,courses,Marché de Bamako,Bamako,10,non,non,1
2026-11-05,Moussa Keïta,1800000,sortie,transfert,Virement reçu,Ségou,22,oui,non,2
2026-11-06,Fatoumata Sow,7500000,sortie,transfert,Paiement suspect,Gao,3,oui,oui,5
2026-11-07,Aminata Diarra,1850000,entree,salaire,Salaire novembre,Bamako,9,non,non,0
```

#### Modèle réalisations
```csv
date,client,realisation,categorie,montant,statut,notes
2026-09-12,Aminata Diarra,Achat véhicule,mobilité,4500000,réalisé,Voiture familiale
2026-10-01,Moussa Keïta,Creation entreprise,entrepreneuriat,2500000,en cours,Société de développement
```

Les modèles sont aussi téléchargeables depuis l'onglet **Import CSV**.
Alias français acceptés : `prenom`, `nom`, `poste`, `entreprise`, `salaire`, `telephone`,
`email`, `region`/`pays`, `ville`, `date_embauche`, `montant`, `sens`, `categorie`,
`description`, `heure`, `nouveau_beneficiaire`, `nouvel_appareil`,
`transactions_derniere_heure`, `realisation`, `statut`.

### 4. Exporter et sauvegarder
Boutons **Exporter CSV** (clients, transactions) et sauvegarde complète :
`/api/export/backup.zip`.

## API

| Méthode | Chemin | Description |
|---|---|---|
| `GET` | `/api/health` | État du service, version du modèle, uptime, nombre de clients |
| `GET` | `/api/model` | Fiche modèle : métriques, features, pondérations, régions |
| `GET` | `/api/regions` | Les 19 régions du Mali + Bamako |
| `POST` | `/api/predict` | Score d'une transaction |
| `POST` | `/api/predict/batch` | Score d'un lot (1 à 5 000 transactions) |
| `GET` | `/api/clients` | Liste des clients (recherche, filtre région) |
| `POST` | `/api/clients` | Créer un client |
| `GET` | `/api/clients/{id}` | Fiche complète : client + profil + transactions + réalisations |
| `PUT` | `/api/clients/{id}` | Modifier un client |
| `DELETE` | `/api/clients/{id}` | Supprimer un client et ses données |
| `POST` | `/api/clients/{id}/transactions` | Ajouter et scorer une transaction |
| `POST` | `/api/clients/{id}/realisations` | Ajouter une réalisation |
| `GET` | `/api/ledger` | Toutes les transactions scorées |
| `GET` | `/api/dashboard` | Agrégats du tableau de bord |
| `POST` | `/api/import` | Analyser (`dry_run: true`) ou confirmer un CSV |
| `GET` | `/api/imports` | Historique des imports |
| `GET` | `/docs` | Swagger interactif |

Exemple de score :

```bash
curl -X POST https://VOTRE-URL/api/predict \
  -H "Content-Type: application/json" \
  -d '{"amount":7500000,"hour":3,"region":"Gao",
       "new_beneficiary":true,"new_device":true,"tx_last_hour":5}'
```

```json
{
  "score": 100.0,
  "level": "Critique",
  "decision": "block",
  "rules_score": 95,
  "ml_probability": 0.995,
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

Règles métier : montant > 5 M (+35) ou > 1 M (+25), heure ≤ 5 (+15), nouveau bénéficiaire
(+15), nouvel appareil (+10), > 3 tx/h (+20), risque pays (le Mali est à 0).
Seuils : `< 35` normale, `35–64` suspecte, `≥ 65` critique.

## Structure

```
app/
  main.py        API FastAPI, schémas, imports, exports, dashboard
  db.py          SQLite : clients, transactions, réalisations, imports, agrégats
  geo.py         régions du Mali, normalisation
  risk.py        profil de risque et santé financière d'un client
  engine.py      chargement du modèle et scoring
  importer.py    lecture CSV, alias, aperçu et import
  scoring.py     règles métier, normalisation des pays, seuils
static/
  index.html     interface (aucune dépendance externe, bouton Actualiser)
model/           modèle entraîné (non versionné, reconstruit au build)
tests/           39 tests (API, règles, clients, imports)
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

## Limites

- **Données de fraude simulées** : le modèle est entraîné sur des labels dérivés des règles.
  Pour un usage réel, réentraîner sur des fraudes observées et calibrer les probabilités.
- **SQLite sur Render gratuit** : le disque est **éphémère**. Les clients et transactions sont
  perdus à chaque redéploiement ou réveil après mise en veille. Exportez régulièrement
  `/api/export/backup.zip`, ou branchez un disque persistant / une base Postgres.
- **Sécurité** : ajouter authentification, limitation de débit et journalisation persistante
  avant tout usage avec de vraies données personnelles.
- **Plan gratuit Render** : le service s'endort après ~15 min ; le premier appel prend 30-60 s.

## Licence

Projet pédagogique — réutilisation libre avec mention.
