@echo off
setlocal
cd /d "%~dp0"
".venv\Scripts\python.exe" run_paper_full_day.py %*
set "paper_exit=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %paper_exit%
