@echo off
rem One-command start for Windows: double-click start.bat (or run it in a terminal)
cd /d "%~dp0"
if not exist .venv (
  echo First run: setting up ^(takes a minute^)...
  py -3 -m venv .venv || python -m venv .venv
  .venv\Scripts\python -m pip install --quiet --upgrade pip
  .venv\Scripts\python -m pip install --quiet -r requirements.txt
)
.venv\Scripts\python run.py %*
