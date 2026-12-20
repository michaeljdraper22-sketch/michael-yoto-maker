@echo off
setlocal
cd /d "%~dp0"
title Michael Yoto Maker
set PORT=8766
echo.
echo   Michael Yoto Maker (MYM)
echo   ------------------------
echo   Starting the local studio and audio service.
echo   Keep this window open while you work. Close it to stop everything.
echo.
echo   URL: http://127.0.0.1:%PORT%/
echo.
start "" /min powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep -Seconds 3; Start-Process 'http://127.0.0.1:%PORT%/'"
python server.py
if errorlevel 1 (
  echo.
  echo The service did not start. If you saw "Port already in use", close the
  echo other Michael Yoto Maker window first, or set YOTO_PORT to another port.
  echo.
  echo Install dependencies with:
  echo     python -m pip install -r requirements.txt
  echo.
  pause
)
