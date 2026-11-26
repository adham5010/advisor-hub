@echo off
REM Advisor - double-click to start. First start installs everything (about 2 minutes).
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo First start: creating the Python environment...
  py -3 -m venv .venv 2>nul || python -m venv .venv
  if not exist ".venv\Scripts\python.exe" (
    echo Python 3.10+ is required. Install it from https://www.python.org/downloads/ ^(tick "Add python.exe to PATH"^) and run this again.
    pause
    exit /b 1
  )
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  ".venv\Scripts\python.exe" -m pytest -q
)
echo Starting Advisor on http://localhost:8000  (close this window to stop it)
start "" http://localhost:8000
".venv\Scripts\python.exe" -m advisor serve
