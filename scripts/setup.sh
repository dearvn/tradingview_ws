#!/usr/bin/env bash
# Create .venv, install Python deps, build the web UI. Safe to re-run.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -x .venv/bin/python ]; then
  if command -v uv >/dev/null; then uv venv -q -p 3.12 .venv
  elif command -v python3.12 >/dev/null; then python3.12 -m venv .venv
  else python3 -m venv .venv; fi
fi
if command -v uv >/dev/null; then VIRTUAL_ENV=.venv uv pip install -q -r server/requirements.txt
else .venv/bin/pip install -q -r server/requirements.txt; fi

if command -v npm >/dev/null; then
  (cd web && npm ci --no-audit --no-fund --silent && npm run -s build)
else
  echo "npm not found - skipping web build (web/dist must already exist)" >&2
fi
echo "setup ok - start with ./scripts/run.sh, then paste your sessionid in Settings (⚙)"
