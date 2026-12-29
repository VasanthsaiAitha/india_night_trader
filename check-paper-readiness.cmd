@echo off
setlocal
cd /d "%~dp0"
if not defined PAPER_PYTHON set "PAPER_PYTHON=.venv\Scripts\python.exe"
"%PAPER_PYTHON%" -B -m scripts.utilities.check_paper_readiness %*
set "paper_exit=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %paper_exit%
