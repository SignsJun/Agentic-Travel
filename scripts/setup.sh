#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
TRAVEL_PYTHON="${TRAVEL_PYTHON:-python3}"
"$TRAVEL_PYTHON" -c 'import sys; assert sys.version_info >= (3,12), "Python 3.12+ required"'
if [ ! -d .venv ]; then
  "$TRAVEL_PYTHON" -m venv .venv
fi
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python scripts/bootstrap_data.py
