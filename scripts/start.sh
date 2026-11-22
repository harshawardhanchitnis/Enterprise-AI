#!/bin/sh
# macOS/Linux version of scripts/start.ps1: prepare what is missing, then run the API and the web app.
#   sh scripts/start.sh                  # prepare and start both (Ctrl+C stops both)
#   sh scripts/start.sh --prepare-only   # only check and prepare (the VS Code task uses this)
set -eu
cd "$(dirname "$0")/.."
ROOT=$(pwd)
PY=.venv/bin/python
EAI=.venv/bin/eai

for port in 8000 5173; do
  if command -v lsof >/dev/null 2>&1 && lsof -nP -iTCP:$port -sTCP:LISTEN >/dev/null 2>&1; then
    echo "Port $port is already in use. Stop that program (or the other copy of this project) and run this again."
    lsof -nP -iTCP:$port -sTCP:LISTEN | tail -n +2
    exit 1
  fi
done

[ -x "$PY" ] || { echo "==> Creating .venv"; python3 -m venv .venv; }
[ -x "$EAI" ] || { echo "==> Installing the project (first time only)"; "$PY" -m pip install -e '.[ml,powerbi,dev]'; }
if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env: add your own FREE OpenRouter or Gemini key to it."
fi
[ -f data/repos/fetched.json ] || { echo "==> Fetching the public source projects"; "$PY" scripts/fetch_demo_estate.py; }
[ -f data/sandbox/wideworldimporters.db ] || { echo "==> Installing the sample databases"; "$PY" scripts/install_datasets.py; }
[ -f data/index/manifest.json ] || { echo "==> Building the search index (about 3 minutes)"; "$EAI" ingest; }
[ -f data/users.db ] || { echo "==> Creating the demo sign-in users"; "$EAI" users seed-demo; }
[ -d apps/web/node_modules ] || { echo "==> Installing the web app packages"; (cd apps/web && npm ci --no-audit --no-fund); }

if [ "${1:-}" = "--prepare-only" ]; then echo "==> Ready"; exit 0; fi

echo "==> Starting the API (port 8000) and the web app (http://localhost:5173). Ctrl+C stops both."
"$EAI" serve &
API=$!
(cd apps/web && npm run dev) &
WEB=$!
trap 'kill $API $WEB 2>/dev/null' INT TERM EXIT
wait
