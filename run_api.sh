#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# Start the FastAPI server locally (headless, no PyQt5 required).
#
# Usage:
#   ./run_api.sh                 # http://127.0.0.1:8000
#   PORT=8011 ./run_api.sh       # custom port
#   RELOAD=1 ./run_api.sh        # auto-reload on code change
#
# Prerequisites (see README_API.md):
#   python3 -m venv .venv
#   .venv/bin/pip install -r requirements-api.txt
#   export API_SECRET_KEY=...    # or put it in .env
# ---------------------------------------------------------------------------
set -euo pipefail

cd "$(dirname "$0")"

# Load .env if present (simple KEY=VALUE lines).
if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi

if [ -z "${API_SECRET_KEY:-}" ]; then
  echo "ERROR: API_SECRET_KEY is not set." >&2
  echo "       export API_SECRET_KEY=dev-secret   (or copy .env.example to .env)" >&2
  exit 1
fi

PYTHON_BIN="${PYTHON_BIN:-.venv/bin/python}"
if [ ! -x "$PYTHON_BIN" ]; then
  echo "ERROR: $PYTHON_BIN not found. Create the venv and install requirements-api.txt first." >&2
  exit 1
fi

HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8000}"

# Apply migrations so the schema is up to date before serving.
echo ">>> alembic upgrade head"
"$PYTHON_BIN" -m alembic upgrade head

ARGS=(app.api.main:app --host "$HOST" --port "$PORT")
if [ "${RELOAD:-0}" = "1" ]; then
  ARGS+=(--reload)
fi

echo ">>> uvicorn ${ARGS[*]}"
exec "$PYTHON_BIN" -m uvicorn "${ARGS[@]}"
