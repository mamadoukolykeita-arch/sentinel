# Déploiement de Sentinel — guide pas à pas

L'application démarre avec une **base vide** (aucun faux client). Les données sont stockées
dans un fichier SQLite (`data/sentinel.db` par défaut). Sur le plan gratuit Render, ce disque
est **éphémère** : voir la section « Données » plus bas.

Trois options, de la plus simple à la plus durable :

| Option | Durée du lien | Machine allumée ? | Compte requis |
|---|---|---|---|
| **A. Render** (recommandé) | Permanent | Non | GitHub + Render |
| **B. Tunnel Cloudflare** | Tant que la fenêtre tourne | Oui | Aucun |
| **C. Docker sur un VPS** | Permanent | Non | Serveur |

---

## A. Render — lien public permanent (recommandé)

### 1. Le code est déjà sur GitHub
Dépôt : **https://github.com/mamadoukolykeita-arch/sentinel**

Le fichier `render.yaml` décrit tout le service (Docker, plan gratuit, healthcheck `/api/health`).
Le modèle est **entraîné automatiquement pendant le build** (`python train.py`), donc le gros
fichier `.joblib` n'est pas versionné.

### 2. Créer le service en un clic

Ouvrir :

**https://render.com/deploy?repo=https://github.com/mamadoukolykeita-arch/sentinel**

1. Se connecter à Render **avec GitHub** (bouton *Sign in with GitHub*).
2. Autoriser Render à lire le dépôt `sentinel` (installation de la GitHub App).
3. Render détecte `render.yaml` → cliquer **Apply** / **Create Web Service**.
4. Attendre la fin du build (2 à 5 min la première fois).
5. Render affiche l'URL définitive, du type :

   ```
   https://sentinel-xxxx.onrender.com
   ```

   Cette URL sert **l'interface**, l'API et `/docs`.

### 3. Vérifier après déploiement
```bash
curl https://sentinel-xxxx.onrender.com/api/health
# {"status":"ok","model_version":"...","docs":"/docs"}

curl https://sentinel-xxxx.onrender.com/api/model
# métriques, features, version du modèle
```

Puis ouvrir l'URL dans un navigateur : le badge en haut à droite doit afficher **API connectée**.

> **Plan gratuit Render** : le service s'endort après ~15 min sans trafic. Le premier appel
> suivant prend 30 à 60 s (écran de chargement). C'est normal. Pour un lien toujours chaud :
> plan payant, ou un « ping » périodique (cron externe) sur `/api/health`.

### 4. Mettre à jour
```bash
git add -A && git commit -m "ma modification"
git push
```
Render redéploie automatiquement (`autoDeploy: true`).

### 5. Variables d'environnement (facultatives)
Dans Render → *Environment* :

| Clé | Valeur | Rôle |
|---|---|---|
| `ALLOWED_ORIGINS` | `https://mon-site.com` | Restreindre le CORS (`*` par défaut) |
| `LOG_LEVEL` | `INFO` | Verbosité des logs |
| `DATABASE_PATH` | `data/sentinel.db` | Emplacement de la base SQLite (facultatif) |
| `SEED_DEMO` | `0` | `0` = base vide (défaut), `1` = jeu de démonstration |
| `PORT` | injecté par Render | Ne pas y toucher |

### 6. Données sur Render (important)

Sur le plan **gratuit**, le système de fichiers est réinitialisé à chaque redéploiement et à
chaque réveil après mise en veille. Les clients et transactions sont donc **perdus**.

Pour conserver les données :
- télécharger régulièrement la sauvegarde `/api/export/backup.zip` ;
- ou ajouter un **disque persistant** Render et pointer `DATABASE_PATH` dessus ;
- ou migrer vers une base Postgres managée (plan payant).

### 7. Domaine personnalisé (facultatif)
Render → *Settings* → *Custom Domain* → suivre les instructions DNS (CNAME).
Render fournit un certificat HTTPS automatique.

---

## B. Lien public immédiat, sans compte (temporaire)

Utile pour montrer l'app à des amis en 30 secondes.

1. Lancer l'application :
   - macOS : `./demarrer.sh`
   - Windows : `demarrer.bat`
2. Dans un **second** terminal :
   - macOS / Linux : `./lien_public.sh`
   - Windows : `LIEN_PUBLIC_WINDOWS.bat`
3. Copier l'adresse affichée :

   ```
   https://quelque-chose.trycloudflare.com
   ```

**Limites** : le lien meurt dès que la fenêtre du tunnel ou de l'application est fermée,
et il faut que l'ordinateur reste allumé. Ce n'est pas un hébergement.

---

## C. Docker sur un VPS (avancé)

```bash
git clone https://github.com/mamadoukolykeita-arch/sentinel.git
cd sentinel
docker build -t sentinel .
docker run -d --name sentinel -p 8000:8000 --restart unless-stopped sentinel
```

Derrière Nginx/Caddy, proxy vers `127.0.0.1:8000`. Penser à HTTPS (Caddy le fait seul).

Sur Railway / Fly.io / Koyeb : créer un service « Docker » à partir du dépôt GitHub,
exposer le port `8000`, healthcheck `/api/health`.

---

## Tests après déploiement

### 1. Vérifier la santé et la base
```bash
curl https://VOTRE-URL/api/health
# {"status":"ok", ..., "database":{"clients":0,"transactions":0}}

curl https://VOTRE-URL/api/regions
# {"count":20,"regions":[...]}
```
Au premier démarrage, `clients` et `transactions` doivent être à **0**.

### 2. Créer un client et une transaction (API)
```bash
# Client
curl -X POST https://VOTRE-URL/api/clients \
  -H "Content-Type: application/json" \
  -d '{"first_name":"Aminata","last_name":"Diarra","position":"Directrice",
       "company":"Sahel Agro","salary":1850000,"phone":"+223 70 12 34 56",
       "region":"Ségou","city":"Ségou"}'

# Transaction critique (remplacer 1 par l'id du client)
curl -X POST https://VOTRE-URL/api/clients/1/transactions \
  -H "Content-Type: application/json" \
  -d '{"amount":7500000,"hour":3,"region":"Gao","direction":"out",
       "new_beneficiary":true,"new_device":true,"tx_last_hour":5}'
```
Attendu : la transaction est créée avec `"level":"Critique"` et un score ≥ 65.

### 3. Tester le moteur de fraude seul
```bash
# Normale
curl -X POST https://VOTRE-URL/api/predict \
  -H "Content-Type: application/json" \
  -d '{"amount":75000,"hour":14,"region":"Bamako"}'
# Suspecte (les indices s'additionnent)
curl -X POST https://VOTRE-URL/api/predict \
  -H "Content-Type: application/json" \
  -d '{"amount":1800000,"hour":22,"region":"Ségou","new_beneficiary":true}'
# Critique
curl -X POST https://VOTRE-URL/api/predict \
  -H "Content-Type: application/json" \
  -d '{"amount":7500000,"hour":3,"region":"Gao",
       "new_beneficiary":true,"new_device":true,"tx_last_hour":5}'
```
Attendu : `Normale`/`allow`, `Suspecte`/`review`, `Critique`/`block`.

### 4. Validation des entrées (doit renvoyer 422)
```bash
curl -i -X POST https://VOTRE-URL/api/predict \
  -H "Content-Type: application/json" \
  -d '{"amount":-5,"hour":12}'
```

### 5. Vérifier l'interface
- Le tableau de bord affiche **0 partout** sur une base neuve et ne bouge pas tout seul.
- Cliquer sur **Actualiser** recharge l'affichage.
- **Clients** → **Nouveau client** → enregistrer : la fiche apparaît.
- Ouvrir la fiche → **+ Transaction** → vérifier le score et le niveau.
- **Import CSV** → **Analyser le fichier** → l'aperçu s'affiche → **Confirmer l'import**.
- **Simulateur** → **Scénario critique** → score proche de 100.
- **Guide** → liste des régions et lien vers `/docs`.
- `/docs` → Swagger interactif (bouton *Try it out*).

---

## Dépannage

| Symptôme | Cause probable | Solution |
|---|---|---|
| Build Render échoue sur `train.py` | Dépendance incompatible | Vérifier les logs ; le Dockerfile utilise Python 3.13 |
| `Modèle introuvable` au démarrage | `train.py` non exécuté | `python train.py`, ou rebuild Docker |
| Le badge reste « Mode démo » | API non joignable / URL relative | Ouvrir l'URL Render directement, vérifier `/api/health` |
| Premier appel très lent | Veille du plan gratuit | Attendre ~60 s, ou passer au plan payant |
| 502 / timeout au build | Plan gratuit 512 Mo | Réduire `--trees` dans le Dockerfile (ex. 80) |
| CORS bloqué | `ALLOWED_ORIGINS` trop strict | Ajouter l'origine exacte, ou `*` pour tester |
| Erreur 422 | Champ manquant/invalide | `amount ≥ 0`, `hour` entre 0 et 23, région du Mali |
| `413` sur un CSV | Fichier trop gros | Limiter à 5 000 lignes |
| Données perdues après redéploiement | Disque Render gratuit éphémère | Export ZIP, disque persistant ou Postgres |
| Compteurs non remis à zéro | Ancienne base conservée | Supprimer `data/sentinel.db` puis relancer (`SEED_DEMO=0`) |
| Région remplacée par Bamako | Orthographe inconnue | Utiliser une région de `/api/regions` |

Logs utiles :
- Render → onglet **Logs**.
- Local : `uvicorn` affiche chaque requête avec un `X-Request-ID` et la latence.

---

## Checklist de mise en ligne

- [ ] Dépôt GitHub à jour, tests locaux verts (`pytest -q`).
- [ ] `render.yaml` présent à la racine.
- [ ] Service Render créé, build réussi.
- [ ] `/api/health` renvoie `status: ok` et `database.clients = 0`.
- [ ] `/api/regions` renvoie les 20 régions du Mali.
- [ ] `/api/model` renvoie les métriques.
- [ ] Interface : badge **API connectée**, bouton **Actualiser** fonctionnel, aucun rafraîchissement auto.
- [ ] Création d'un client + transaction + réalisation OK.
- [ ] Les 3 scénarios du simulateur donnent les niveaux attendus.
- [ ] Import CSV : aperçu puis confirmation, doublons ignorés.
- [ ] URL ajoutée dans le README et partagée.
