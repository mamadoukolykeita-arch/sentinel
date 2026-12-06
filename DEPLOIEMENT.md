# Déploiement de Sentinel — guide pas à pas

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
| `PORT` | injecté par Render | Ne pas y toucher |

### 6. Domaine personnalisé (facultatif)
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

### Transaction normale
```bash
curl -X POST https://VOTRE-URL/api/predict \
  -H "Content-Type: application/json" \
  -d '{"amount":75000,"hour":14,"country":"Mali"}'
```
Attendu : `"level":"Normale"`, `"decision":"allow"`.

### Transaction suspecte
```bash
curl -X POST https://VOTRE-URL/api/predict \
  -H "Content-Type: application/json" \
  -d '{"amount":1800000,"hour":22,"country":"France","new_beneficiary":true}'
```
Attendu : `"level":"Suspecte"`, `"decision":"review"`.

### Fraude probable
```bash
curl -X POST https://VOTRE-URL/api/predict \
  -H "Content-Type: application/json" \
  -d '{"amount":7500000,"hour":3,"country":"Pays sous surveillance",
       "new_beneficiary":true,"new_device":true,"tx_last_hour":5}'
```
Attendu : `"level":"Critique"`, `"decision":"block"`, score ≥ 65.

### Lot
```bash
curl -X POST https://VOTRE-URL/api/predict/batch \
  -H "Content-Type: application/json" \
  -d '{"transactions":[{"amount":75000,"hour":14,"country":"Mali"},
       {"amount":7500000,"hour":3,"country":"AE",
        "new_beneficiary":true,"new_device":true,"tx_last_hour":5}]}'
```

### Validation des entrées (doit renvoyer 422)
```bash
curl -i -X POST https://VOTRE-URL/api/predict \
  -H "Content-Type: application/json" \
  -d '{"amount":-5,"hour":12}'
```

### Interface
- Tableau de bord : KPI non vides, flux qui bouge toutes les 4 s.
- **Analyser** → bouton **Fraude évidente** → score proche de 100.
- **Import CSV** → **Essayer un exemple** → 6 lignes, 3 critiques.
- **Guide & API** → documentation intégrée.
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
| Erreur 422 | Champ manquant/invalide | `amount ≥ 0`, `hour` entre 0 et 23, pays reconnu |
| `413` sur un CSV | Fichier trop gros | Limiter à 5 000 lignes |

Logs utiles :
- Render → onglet **Logs**.
- Local : `uvicorn` affiche chaque requête avec un `X-Request-ID` et la latence.

---

## Checklist de mise en ligne

- [ ] Dépôt GitHub à jour, tests locaux verts (`pytest -q`).
- [ ] `render.yaml` présent à la racine.
- [ ] Service Render créé, build réussi.
- [ ] `/api/health` renvoie `status: ok`.
- [ ] `/api/model` renvoie les métriques.
- [ ] Interface : badge **API connectée**.
- [ ] Les 3 scénarios de test donnent les niveaux attendus.
- [ ] Import CSV fonctionne.
- [ ] URL ajoutée dans le README et partagée.
