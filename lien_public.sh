#!/usr/bin/env bash
# Sentinel — lien public temporaire (Cloudflare Tunnel, sans compte).
# L'application doit déjà tourner sur http://localhost:8000 (./demarrer.sh).
set -euo pipefail

if ! curl -fsS --max-time 3 http://localhost:8000/api/health >/dev/null 2>&1; then
  echo "L'application ne répond pas sur http://localhost:8000."
  echo "Lancez d'abord :  ./demarrer.sh"
  exit 1
fi

command -v cloudflared >/dev/null 2>&1 || {
  echo "cloudflared est requis."
  echo "  macOS  : brew install cloudflared"
  echo "  Linux  : https://github.com/cloudflare/cloudflared/releases"
  echo "  Windows: winget install --id Cloudflare.cloudflared"
  exit 1
}

echo ""
echo "Un lien du type https://xxxx.trycloudflare.com va s'afficher."
echo "Partagez-le : il reste actif tant que cette fenêtre et l'application tournent."
echo ""
exec cloudflared tunnel --url http://localhost:8000
