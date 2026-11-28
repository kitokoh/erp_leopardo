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

### Migrations

| Revision | What it does |
|---|---|
| `a6de7289bbd6` | Initial schema (all tables). |
| `b7f1c2d4e5a6` | Adds `task_dependencies` — the execution-order edges between production steps. |
| `c8a2d3e4f5b7` | Adds `milestones` — the dated checkpoints of a production order. |
| `d9b3e5f7a1c2` | Aligns the partner schema with `partners_crud`: adds `partners.collaboration_end_date` / `partner_type`, the missing `partner_documents` columns, and the `partner_interactions` table. |

### Seeded on startup

The API lifespan seeds the production statuses if they are missing (idempotent,
never overwrites an existing row):

* orders (`status_type='Project'`): **Planning**, **En production**, **Livre**
* steps (`status_type='Task'`): **A faire**, **En cours**, **Termine**

Without them a production order is created with a NULL status and the
production dropdowns are empty. To seed manually:

```bash
.venv/bin/python -m app.db.seeders.production_status_seeder
```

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
# Production flow (order -> steps -> progress -> delete) + real step dependencies
API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/db/test_production_flow.py -q

# Clients and users CRUD, run against a real migrated SQLite database
API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/db/test_clients_crud.py app/tests/db/test_users_crud.py -q

# HTTP integration tests of the production module (routing, status codes,
# error mapping, dependency graph, milestones, KPIs, audit trail)
API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/api/test_production_api.py -q

# HTTP integration tests of the client module + the production/client link
# (register a client, validate client_id, soft delete, pagination, access gates)
API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/api/test_clients_api.py -q

# HTTP integration tests of the partner module + the multi-module access gates
# (partner CRUD, categories, SQL pagination, per-module role gates)
API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/api/test_partners_api.py -q

# Accounting CRUD against the migrated schema
API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/accounting -q

# Media manager against the migrated schema (async operations)
API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/test_media_manager.py -q

# Text extraction utilities
API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/utils/test_text_extraction.py -q

# Performance module (goals) — self-contained, real JWTs, real roles
API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/api/test_performance_api.py -q

# Everything under app/tests/db (many modules are still legacy and fail)
API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/db/ -q --continue-on-collection-errors
```

### The reference suite

The suites that must stay green (218 tests, all passing):

```bash
API_SECRET_KEY=test .venv/bin/python -m pytest \
  app/tests/db/test_production_flow.py \
  app/tests/db/test_clients_crud.py app/tests/db/test_users_crud.py \
  app/tests/db/test_products_crud.py app/tests/db/test_partner_crud.py \
  app/tests/db/test_company_assets_crud.py app/tests/db/test_invoices_crud.py \
  app/tests/api/test_production_api.py app/tests/api/test_clients_api.py \
  app/tests/api/test_partners_api.py \
  app/tests/accounting app/tests/utils/test_text_extraction.py \
  app/tests/test_media_manager.py -q
```

`pytest-asyncio` is required for the media manager's `async def` operations; it
is in `requirements-api.txt` and `asyncio_mode = "auto"` is set in
`pyproject.toml`. Without it those tests are reported as "async def functions are
not natively supported" and never run.

### Collection is clean

`pytest app/tests` used to abort with `Interrupted: 17 errors during collection`
and run **zero** tests. Two causes, both fixed:

* 14 GUI modules import `PyQt5` (and one imports `sounddevice`) at module scope.
  `app/tests/conftest.py` now ignores them **only when the dependency is really
  missing** — on a machine with PyQt5 installed they are still collected and
  run. The header of a run states which families were left out.
* 3 modules imported things that do not exist (`from db.session_manager import
  Base`, `from app.models.db.users.employee import Employee`, and two fixtures
  that were never defined). They are repaired.

`pytest app/tests --collect-only` now reports **0 errors, 640 tests**.

> Note: running the *whole* `app/tests` tree in one process still errors on
> legacy modules that reset the global engine mid-run (pre-existing, unrelated
> to the production/client modules). Run the suites by directory, as above.


`test_clients_crud.py` and `test_users_crud.py` build their own database by
running `alembic upgrade head` into a temporary file, so they exercise the real
schema instead of a hand-written one. The same pattern is used by
`test_products_crud.py`, `test_partner_crud.py`,
`test_company_assets_crud.py` and `test_invoices_crud.py`, which were rewritten
to run against the migrated schema and the real CRUD signatures.

## 7a. Permissions

Every business route declares a role gate, so a read-only account cannot rewrite
the shop floor's plan or the customer list. The policies are declared **once**,
in `app/security/policies.py`, and turned into FastAPI dependencies by
`app/security/access.py`:

```python
@router.post("", dependencies=[Depends(require_module_write("clients"))])
```

| Module | Read | Write |
|---|---|---|
| `production` | all known roles | `Administrator`, `super_admin`, `Operator` |
| `clients` | all known roles | `Administrator`, `super_admin`, `Operator` |
| `products` | all known roles | `Administrator`, `super_admin`, `Operator` |
| `assets` | all known roles | `Administrator`, `super_admin`, `Operator` |
| `partners` | all known roles | `Administrator`, `super_admin`, `Operator` |
| `invoices` | all known roles | `Administrator`, `super_admin` (accounting document) |
| `accounting` | all known roles | `Administrator`, `super_admin` (accounting document) |
| `payments` | all known roles | `Administrator`, `super_admin` (money movement) |
| `expenses` | all known roles | `Administrator`, `super_admin` (money movement) |
| `recruitment` | all known roles | `Administrator`, `super_admin` (hiring is not an atelier operation) |

A refused call answers `403` with `<module>_write_forbidden` (or
`<module>_read_forbidden`); an unknown role is refused rather than silently
allowed. The deprecated flat production routes are gated too, so they are not a
bypass.

`Operator` is deliberately allowed to write the **operational** modules
(production, clients, products, assets, partners): it is the shop-floor role, and
without it the platform is unusable for the company that produces its own goods.
It is deliberately **not** allowed to write the accounting, finance and HR
modules — signing a journal entry, recording a payment or hiring someone is not
an atelier operation.

The accounting router declares its read gate on the router itself and its write
gate per route, so the whole module is covered at once, including routes added
later.

`app/production/permissions.py` re-exports the production policy under the names
the production code and its tests already use, so there is a single source of
truth and no drift between modules.

## 7e. Partners

The partner module had **no API at all**: partners (suppliers, subcontractors,
distributors) could only be recorded from the PyQt5 dialogs. A B2B producer that
subcontracts part of a project could not register that partner from the platform.

```
GET    /api/partners                     list (search, category, status, type, skip/limit)
POST   /api/partners                     register a partner
GET    /api/partners/search?q=           lightweight name search
GET    /api/partners/categories          list categories
POST   /api/partners/categories          create (or reuse) a category
DELETE /api/partners/categories/{id}     delete a category (409 if still in use)
GET    /api/partners/{partner_id}        read one
PATCH  /api/partners/{partner_id}        partial update
DELETE /api/partners/{partner_id}        delete
```

Rules enforced by `app/partners/service.py`:

* `partner_name` is required and trimmed;
* an email address cannot be shared by two partners (`409 duplicate_partner_email`);
* a partner cannot be attached to a category that does not exist
  (`422 unknown_partner_category`) — SQLite does not enforce the foreign key
  unless the PRAGMA is on, so the rule is checked in the service;
* a category still used by a partner cannot be deleted (`409 partner_category_in_use`);
* deleting a partner removes its contacts, documents and interactions explicitly,
  because SQLite only honours `ON DELETE CASCADE` when the foreign-key PRAGMA is
  enabled for the connection.

The listing paginates and filters **in SQL** (`LIMIT`/`OFFSET` + `COUNT(*)` on the
same predicate), so `total` and the page can never disagree.

## 7d. Clients

The production module validates the `client_id` of an order against the client
table, but no client API existed: a B2B producer could only register the
customer whose project it just won from the desktop GUI. `app/api/clients.py`
closes that gap.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/clients` | list — `search`, `category`, `status_id`, `skip`, `limit`, `include_deleted` |
| `POST` | `/api/clients` | register a client |
| `GET` | `/api/clients/search?q=` | lightweight name search (order form) |
| `GET` | `/api/clients/{client_id}` | read one |
| `PATCH` | `/api/clients/{client_id}` | partial update |
| `DELETE` | `/api/clients/{client_id}` | soft delete |

Rules enforced by `app/clients/service.py`:

* `created_by_user_id` always comes from the authenticated user — a caller
  cannot attribute a client to someone else.
* `project_identifier` must be unique (the DB has no constraint on it), so two
  clients cannot produce ambiguous project references.
* `DELETE` is a **soft** delete: production orders, invoices and documents
  reference the client, so removing the row would orphan them. A soft-deleted
  client is refused as a `client_id` for a new production order.
* Listing applies its filters and pagination **in SQL** and returns
  `total` / `count` / `has_more`.

## 7c. Listing, pagination and export

`GET /api/production/orders` applies its filters and its pagination **in SQL**
(`projects_crud.list_projects_paginated`) and returns a real page:

```json
{
  "orders": [],
  "count": 2,
  "total": 5,
  "skip": 0,
  "limit": 2,
  "has_more": true
}
```

`total` is the number of rows matching the filters before pagination, so a
client can render a pager. `count` is kept for backward compatibility.

Two read routes export the production report of one order:

| Route | Content |
|---|---|
| `GET /api/production/orders/{id}/report` | JSON: order header, derived progress, every step with its `is_blocked` / `is_overdue` flags, the dependency edges, the milestones. |
| `GET /api/production/orders/{id}/report.csv` | The same report as a downloadable CSV (`Content-Disposition: attachment`), one row per step then one per milestone. |

The report is built from the same helpers the dashboard uses, so it cannot
disagree with what the screens show.

## 7b. Production module layout

The production flow (win a project → capture everything → manage it) is split
in two layers:

```
app/production/            domain layer, no HTTP
  errors.py                domain exceptions carrying their HTTP status
  schemas.py               Pydantic request models + validation rules
  service.py               business rules: validation, progress, dependency
                           graph, audit trail, CRUD orchestration

app/api/production/        HTTP layer, no business rules
  router.py                assembles the sub-routers under /api/production
  orders.py                /orders
  steps.py                 /orders/{id}/steps
  dependencies.py          /orders/{id}/steps/{id}/dependencies
  milestones.py            /orders/{id}/milestones
  kpis.py                  /orders/{id}/kpis
  statuses.py              /statuses
  legacy.py                deprecated flat routes (kept for old clients)
```

`orders.py` also serves the two report routes (`/orders/{id}/report` and
`/orders/{id}/report.csv`).

Routes are nested under the order they belong to, so a step is never addressed
without its order and a client cannot mutate a step of another order by
guessing its id. The old flat routes (`PATCH /steps/{id}`,
`DELETE /steps/{id}`) still work but are marked `deprecated` in the OpenAPI
schema.

### Business rules enforced by the service

| Rule | Answer |
|---|---|
| The client of an order must exist | `422 unknown_client` |
| The manager must exist | `422 unknown_manager` |
| `deadline_date` cannot precede `start_date` | `422 invalid_date_range` |
| Step names must be unique inside an order | `422 duplicate_step` |
| A status name must exist | `422 unknown_status` |
| A step cannot depend on itself | `409 self_dependency` |
| A dependency cannot close a cycle | `409 dependency_cycle` |
| A dependency cannot be declared twice | `409 duplicate_dependency` |
| A dependency cannot cross two orders | `404 step_not_found` |
| A step cannot be completed while a predecessor is open | `409 step_blocked` |

Progress is **derived** from the steps (share of steps in a completion status)
whenever a step changes, so the order header cannot drift away from its steps.
An explicit `progress_percentage` still wins when a caller sends one.

Every mutation is written to `activity_log` as `production.<action>` and is
readable through `GET /orders/{id}/events`.

## 8. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `RuntimeError: API_SECRET_KEY environment variable not set` | Export `API_SECRET_KEY` (or use `.env` + `run_api.sh`). |
| `Database session factory is not initialized` | The engine was not initialised. Use `run_api.sh`, or call `session_manager.initialize_engine_and_session(...)` before serving. |
| `no such table: ...` | Migrations not applied: `.venv/bin/python -m alembic upgrade head`. |
| `ModuleNotFoundError: PyQt5` | You imported a GUI module. The API itself does not need Qt; install `requirements-api.txt`, not the GUI stack. |
| `OSError: cannot load library 'libgobject-2.0-0'` (WeasyPrint) | Install the system libraries from step 1. |
| Production order created with a NULL status | The statuses were not seeded. Restart the API (the lifespan seeds them) or run the seeder command from section 4. |
| `no such table: task_dependencies` | Migration `b7f1c2d4e5a6` not applied: `.venv/bin/python -m alembic upgrade head`. |
| `no such table: milestones` | Migration `c8a2d3e4f5b7` not applied: `.venv/bin/python -m alembic upgrade head`. |
| `no such table: partner_interactions` | Migration `d9b3e5f7a1c2` not applied: `.venv/bin/python -m alembic upgrade head`. |
| `403 production_write_forbidden` | The account's role is not allowed to write production data. Use an `Administrator`, `super_admin` or `Operator` account. |
| Migrations ran but the API still says `no such table` | `DATABASE_PATH` and the Alembic target point at different files. Both now read `DATABASE_PATH`; export it once for both commands, or leave it unset so both use `app/app_data.db`. |
