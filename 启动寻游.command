#!/bin/zsh
set -eu
cd "${0:A:h}"
export PYTHONPATH="$PWD/src"
# Finder launches without an interactive shell's Node version manager.
if ! command -v npx >/dev/null; then
  if [[ -s "$HOME/.nvm/nvm.sh" ]]; then
    source "$HOME/.nvm/nvm.sh"
  fi
fi
exec .venv/bin/python scripts/travel_studio.py --open
