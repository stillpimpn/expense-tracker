#!/usr/bin/env bash
# One-command start for macOS / Linux:  ./start.sh
# First run creates a private Python environment in .venv and installs dependencies.
set -e
cd "$(dirname "$0")"
PY=python3
command -v $PY >/dev/null 2>&1 || PY=python
if [ ! -d .venv ]; then
  echo "First run: setting up (takes a minute)..."
  $PY -m venv .venv
  .venv/bin/python -m pip install --quiet --upgrade pip
  .venv/bin/python -m pip install --quiet -r requirements.txt
fi
exec .venv/bin/python run.py "$@"
