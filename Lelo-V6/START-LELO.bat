@echo off
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  py -3.13 -m venv .venv
  if errorlevel 1 goto failed
)
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto failed
if exist settings.local.bat call settings.local.bat
if not defined IDLE_BASE_URL set IDLE_BASE_URL=http://localhost:8000
 echo.
 echo Lelo runs at http://localhost:8000 -- keep this window open.
 echo Configure settings.local.bat for real registration and email recovery.
 start "Lelo browser" powershell -NoProfile -Command "for ($i=0; $i -lt 30; $i++) { try { if ((Invoke-WebRequest -UseBasicParsing http://localhost:8000/health -TimeoutSec 2).StatusCode -eq 200) { Start-Process http://localhost:8000; break } } catch {}; Start-Sleep -Seconds 1 }"
.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
if errorlevel 1 goto failed
exit /b 0
:failed
 echo Lelo could not start. Install Python 3.13 and check the error above.
 pause
exit /b 1
