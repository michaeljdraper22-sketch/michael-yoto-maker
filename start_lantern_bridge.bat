@echo off
setlocal
cd /d "%~dp0"
title Michael Yoto Maker - Lantern Bridge
echo.
echo   MYM Lantern bridge
echo   ------------------
echo   Keep normal MYM running in its own window.
echo   This starts the token-protected bridge and a temporary public Cloudflare URL.
echo   Requires cloudflared once:  winget install --id Cloudflare.cloudflared -e
echo   Close this window or press Ctrl+C when you are finished sharing.
echo.
python lantern_bridge.py --tunnel
if errorlevel 1 (
  echo.
  echo The bridge did not start. Check the message above.
  echo Install dependencies with: python -m pip install -r requirements.txt
  echo.
  pause
)
