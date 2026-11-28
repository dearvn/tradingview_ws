#!/usr/bin/env bash
# Run the chart server: random free port, fresh access token, opens the browser logged in.
#   ./scripts/run.sh                 start + open browser
#   ./scripts/run.sh --no-browser    start only
#   ./scripts/run.sh open            open the running instance again
#   PORT=8000 ./scripts/run.sh       fixed port (needed by the Vite dev proxy)
# Listening on another interface: HOST=0.0.0.0 ALLOWED_HOSTS=mybox.local (token still required).
set -euo pipefail
cd "$(dirname "$0")/.."
[ -x .venv/bin/python ] || ./scripts/setup.sh
exec .venv/bin/python -m server "$@"
