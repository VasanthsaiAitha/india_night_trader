@echo off
setlocal
cd /d "%~dp0"
set "NIGHT_TRADER_ENABLE_LIVE_TEST="
if not exist ".venv\Scripts\python.exe" goto setup
if not exist "dashboard\node_modules\.bin\vite.cmd" goto setup
choice /C PS /T 20 /D P /M "P = PAPER and broker reads (default), S = allow supervised real order confirmations"
if errorlevel 3 exit /b 1
if errorlevel 2 set "NIGHT_TRADER_ENABLE_LIVE_TEST=YES"
start "India Night Trader backend" ".venv\Scripts\python.exe" -m uvicorn report_api:app --host 127.0.0.1 --port 8000
set "NIGHT_TRADER_ENABLE_LIVE_TEST="
call npm --prefix dashboard run dev -- --strictPort --open
exit /b
:setup
echo Install dependencies first using docs\guides\local-setup.md
pause
exit /b 1
