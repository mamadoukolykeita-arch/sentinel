@echo off
rem Sentinel - lien public temporaire (Windows, Cloudflare Tunnel)
where cloudflared >nul 2>nul
if errorlevel 1 (
  echo cloudflared est requis.
  echo Installez-le : winget install --id Cloudflare.cloudflared
  pause
  exit /b 1
)
echo.
echo Un lien https://xxxx.trycloudflare.com va s'afficher.
echo Laissez cette fenetre ouverte. Ctrl+C pour arreter.
echo.
cloudflared tunnel --url http://localhost:8000
pause
