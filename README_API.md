# Running the API locally

The FastAPI server (`app/api/main.py`) can run **headless** — no PyQt5 / desktop
GUI required. This document covers installation, environment variables and the
launch commands.

---

## 1. Prerequisites

* Python 3.10+ (tested on 3.11)
* `pip` and `venv`
* On Debian/Ubuntu, WeasyPrint (used for PDF generation) needs system libraries:

```bash
sudo apt-get install -y libpango-1.0-0 libpangocairo-1.0-0 libcairo2 \
                        libgdk-pixbuf-2.0-0 libffi-dev shared-mime-info
```

## 2. Install

```bash
cd erp_leopardo
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements-api.txt
```

`requirements-api.txt` is the **API-only** dependency set. The full desktop app
needs the larger Poetry set in `pyproject.toml` (`poetry install`), which pulls
in PyQt5 and is not required to serve the API.

## 3. Environment variables

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `API_SECRET_KEY` | **yes** | — | JWT signing key. The API raises `RuntimeError` at import if unset. |
| `DATABASE_PATH` | no | `app/app_data.db` | Absolute path to the SQLite file. |
| `DEFAULT_ADMIN_PASSWORD` | no | `admin` | Password for the seeded default admin. |
| `ALEMBIC_DATABASE_URL` | no | from `alembic.ini` | Overrides the DB used by migrations. |

```bash
cp .env.example .env
# then edit .env and set a real API_SECRET_KEY
```

## 4. Database

Apply the migrations (creates/updates the schema):

```bash
.venv/bin/python -m alembic upgrade head
```

The API also runs this automatically at startup via `run_api.sh`.

## 5. Launch

**Recommended — the helper script** (loads `.env`, runs migrations, starts uvicorn):

```bash
./run_api.sh                 # http://127.0.0.1:8000
PORT=8011 ./run_api.sh       # custom port
RELOAD=1 ./run_api.sh        # auto-reload on code change
```

**Manual equivalent:**

```bash
export API_SECRET_KEY=dev-secret
.venv/bin/python -m alembic upgrade head
.venv/bin/python -m uvicorn app.api.main:app --host 127.0.0.1 --port 8000
```

Interactive docs: <http://127.0.0.1:8000/docs>

## 6. Smoke test

```bash
# 1. Get a token (the default admin is seeded on first migration)
TOKEN=$(curl -s -X POST http://127.0.0.1:8000/api/auth/token \
        -d "username=admin&password=admin" | python3 -c "import sys,json;print(json.load(sys.stdin)['access_token'])")

# 2. List production statuses
curl -s -H "Authorization: Bearer $TOKEN" \
     "http://127.0.0.1:8000/api/production/statuses?status_type=Project"

# 3. Open a production order with its steps
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
     -d '{"project_name":"PO-1","client_id":"<client-uuid>","steps":["Conception","Fabrication"]}' \
     http://127.0.0.1:8000/api/production/orders
```

## 7. Tests

```bash
API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/db/test_production_flow.py -q
```

## 8. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `RuntimeError: API_SECRET_KEY environment variable not set` | Export `API_SECRET_KEY` (or use `.env` + `run_api.sh`). |
| `Database session factory is not initialized` | The engine was not initialised. Use `run_api.sh`, or call `session_manager.initialize_engine_and_session(...)` before serving. |
| `no such table: ...` | Migrations not applied: `.venv/bin/python -m alembic upgrade head`. |
| `ModuleNotFoundError: PyQt5` | You imported a GUI module. The API itself does not need Qt; install `requirements-api.txt`, not the GUI stack. |
| `OSError: cannot load library 'libgobject-2.0-0'` (WeasyPrint) | Install the system libraries from step 1. |
