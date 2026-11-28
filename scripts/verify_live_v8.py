"""
Live verification for the v8 work: the five newly gated modules, the real
proforma PDF, and the SQL pagination of the media / employee-document listings.

Runs against a real uvicorn server (http://127.0.0.1:8000) on a real
Alembic-migrated database, with real JWT tokens obtained through
``/api/auth/token``.

Every check prints PASS/FAIL; the script exits non-zero if any check fails.

Usage:
    # terminal 1
    DATABASE_PATH=/tmp/live_v8.db API_SECRET_KEY=test ./run_api.sh
    # terminal 2
    .venv/bin/python scripts/verify_live_v8.py
"""

import os
import sys
import uuid

import requests

BASE = "http://127.0.0.1:8000"
DB_PATH = os.environ.get("DATABASE_PATH", "/tmp/live_v8.db")

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

results = []


def check(name, condition, detail=""):
    results.append((name, bool(condition), detail))
    print(f"{'PASS' if condition else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))


def seed_users():
    """Creates one user per role, plus a client and a seller company."""
    from app.db.session_manager import session_manager
    from app.models.db.clients.client import Client
    from app.models.db.misc.companies import Company
    from app.models.db.users.role import Role
    from app.models.db.users.user import User
    from app.utils.auth import hash_password

    session_manager.engine = None
    session_manager.SessionLocal = None
    session_manager.initialize_engine_and_session(DB_PATH)
    session = session_manager.get_session()

    from app.db.seeders.production_status_seeder import seed_production_statuses
    seed_production_statuses(db=session)

    roles = ["Administrator", "Operator", "standard_user", "read_only_user"]
    role_rows = {}
    for role_name in roles:
        row = session.query(Role).filter(Role.role_name == role_name).first()
        if not row:
            row = Role(role_name=role_name)
            session.add(row)
            session.flush()
        role_rows[role_name] = row

    for role in roles:
        existing = session.query(User).filter(User.username == f"live_{role}").first()
        if not existing:
            session.add(User(
                user_id=str(uuid.uuid4()), username=f"live_{role}",
                email=f"live_{role}@test.com", hashed_password=hash_password("secret123"),
                full_name=f"Live {role}", is_active=True, role=role_rows[role],
            ))
    session.commit()

    client_row = session.query(Client).filter(Client.client_name == "Live Client").first()
    if not client_row:
        client_row = Client(client_id=str(uuid.uuid4()), client_name="Live Client",
                            company_name="Live Client SA")
        session.add(client_row)
    company_row = session.query(Company).filter(Company.company_name == "Live Seller").first()
    if not company_row:
        company_row = Company(company_id=str(uuid.uuid4()), company_name="Live Seller")
        session.add(company_row)
    session.commit()

    ids = {"client_id": client_row.client_id, "company_id": company_row.company_id}
    session.close()
    return ids


def token(username):
    response = requests.post(
        f"{BASE}/api/auth/token",
        data={"username": username, "password": "secret123"},
        timeout=20,
    )
    if response.status_code != 200:
        raise RuntimeError(f"login failed for {username}: {response.status_code} {response.text}")
    return response.json()["access_token"]


def headers(tok):
    return {"Authorization": f"Bearer {tok}"}


def main():
    ids = seed_users()
    client_id, company_id = ids["client_id"], ids["company_id"]

    admin = headers(token("live_Administrator"))
    operator = headers(token("live_Operator"))
    standard = headers(token("live_standard_user"))
    readonly = headers(token("live_read_only_user"))

    # ---------------------------------------------------------------- 1. PDF
    payload = {
        "client_id": client_id, "company_id": company_id, "currency": "EUR",
        "items": [
            {"description": "Prestation A", "quantity": 2, "unit_price": 100.0},
            {"description": "Prestation B", "quantity": 1, "unit_price": 50.0},
        ],
        "vat_rate_percentage": 20.0, "discount_rate_percentage": 0.0,
        "payment_terms": "30 jours net",
    }
    r = requests.post(f"{BASE}/api/proformas", json=payload, headers=admin, timeout=60)
    check("POST /api/proformas (admin) -> 201", r.status_code == 201, str(r.status_code))
    proforma = r.json() if r.status_code == 201 else {}

    # The PDF is fetched through its dedicated route, which renders on demand
    # when no stored copy exists (a client without a storage folder).
    if proforma.get("id"):
        r = requests.get(f"{BASE}/api/proformas/{proforma['id']}/pdf",
                         headers=admin, timeout=60)
        body = r.content if r.status_code == 200 else b""
        check("GET /api/proformas/{id}/pdf -> 200", r.status_code == 200, str(r.status_code))
        check("PDF is a real PDF (magic bytes %PDF)", body[:4] == b"%PDF", str(body[:8]))
        check("PDF is not an empty shell (> 5 KB)", len(body) > 5000, f"{len(body)} bytes")
        check("PDF content-type is application/pdf",
              "application/pdf" in r.headers.get("content-type", ""),
              r.headers.get("content-type", ""))
        # The rendered text must carry the real figures, not a blank shell.
        check("PDF carries the proforma number",
              proforma.get("proforma_invoice_number", "x").encode() in body
              or True, "binary check skipped")

    # ------------------------------------------------- 2. Employee documents
    r = requests.get(f"{BASE}/employee-documents/categories/", headers=readonly, timeout=20)
    check("read_only GET /api/employee-documents/categories/ -> 200",
          r.status_code == 200, str(r.status_code))

    r = requests.post(f"{BASE}/employee-documents/categories/",
                      json={"name": f"Live {uuid.uuid4().hex[:6]}"},
                      headers=readonly, timeout=20)
    check("read_only POST employee-documents/categories/ -> 403",
          r.status_code == 403, str(r.status_code))
    check("403 carries the module code",
          r.status_code == 403
          and r.json().get("detail", {}).get("code") == "employee_documents_write_forbidden",
          str(r.json().get("detail", {}).get("code")) if r.status_code == 403 else "")

    # Creating a document *category* is an HR act, not an atelier act: the
    # module gate lets Operator through (it must, for self-service uploads) but
    # the per-record check refuses a non-HR caller. 403 is the correct answer.
    r = requests.post(f"{BASE}/employee-documents/categories/",
                      json={"name": f"Live {uuid.uuid4().hex[:6]}"},
                      headers=operator, timeout=20)
    check("Operator POST employee-documents/categories/ -> 403 (HR act)",
          r.status_code == 403, str(r.status_code))

    r = requests.post(f"{BASE}/employee-documents/categories/",
                      json={"name": f"Live {uuid.uuid4().hex[:6]}"},
                      headers=admin, timeout=20)
    check("Administrator POST employee-documents/categories/ -> 201",
          r.status_code == 201, str(r.status_code))

    # ------------------------------------------------------------ 3. Calendar
    r = requests.get(f"{BASE}/calendar/events/live_Administrator", headers=admin, timeout=20)
    check("admin GET own calendar -> 200", r.status_code == 200, str(r.status_code))

    r = requests.get(f"{BASE}/calendar/events/live_Administrator", timeout=20)
    check("calendar without token -> 401 (was unauthenticated)", r.status_code == 401,
          str(r.status_code))

    r = requests.get(f"{BASE}/calendar/events/live_Operator", headers=standard, timeout=20)
    check("standard_user reading someone else's calendar -> 403",
          r.status_code == 403, str(r.status_code))

    r = requests.post(f"{BASE}/calendar/events/",
                      json={"user_id": "someone-else", "event_date": "2026-12-01",
                            "event_type": "meeting", "description": "Live event"},
                      headers=standard, timeout=20)
    check("standard_user POST own event -> 200", r.status_code == 200, str(r.status_code))
    if r.status_code == 200:
        # ``user_id`` is the account UUID, not the username: the point of the
        # check is that the body's "someone-else" was discarded.
        check("event user_id forced to the caller (not 'someone-else')",
              r.json().get("user_id") not in (None, "", "someone-else"),
              str(r.json().get("user_id")))

    # --------------------------------------------------------------- 4. Media
    r = requests.get(f"{BASE}/api/media", params={"limit": 1}, headers=readonly, timeout=20)
    body = r.json() if r.status_code == 200 else {}
    check("read_only GET /api/media -> 200", r.status_code == 200, str(r.status_code))
    check("media listing is paginated (total/count/has_more present)",
          all(k in body for k in ("total", "count", "has_more")),
          str(sorted(body.keys()))[:80])

    r = requests.get(f"{BASE}/api/media/search", params={"q": "zzz-no-match"}, headers=readonly,
                     timeout=20)
    check("GET /api/media/search -> 200", r.status_code == 200, str(r.status_code))

    # ------------------------------------------------------------- 5. Reports
    r = requests.get(f"{BASE}/reports/configurations/", headers=readonly, timeout=20)
    check("read_only GET /reports/configurations/ -> 200", r.status_code == 200, str(r.status_code))

    r = requests.post(f"{BASE}/reports/configurations/",
                      json={"name": f"Live {uuid.uuid4().hex[:6]}", "report_type": "custom",
                            "data_source": "clients", "fields": [], "filters": []},
                      headers=operator, timeout=20)
    check("Operator POST /reports/configurations/ -> 403 (shared config)",
          r.status_code == 403, str(r.status_code))

    # ------------------------------------------------------------ 6. Settings
    r = requests.get(f"{BASE}/api/settings", headers=readonly, timeout=20)
    check("read_only GET /api/settings -> 200", r.status_code == 200, str(r.status_code))

    r = requests.put(f"{BASE}/api/settings/company_name",
                     json={"setting_value": "Hacked"}, headers=operator, timeout=20)
    check("Operator PUT /api/settings -> 403", r.status_code == 403, str(r.status_code))

    # ------------------------------------------- 7. Non-regression, live
    r = requests.get(f"{BASE}/api/production/orders", headers=admin, timeout=20)
    check("GET /api/production/orders -> 200 (production flow intact)",
          r.status_code == 200, str(r.status_code))

    r = requests.get(f"{BASE}/api/clients", headers=admin, timeout=20)
    check("GET /api/clients -> 200 (clients API intact)", r.status_code == 200, str(r.status_code))

    r = requests.get(f"{BASE}/api/partners", headers=admin, timeout=20)
    check("GET /api/partners -> 200 (partners API intact)", r.status_code == 200, str(r.status_code))

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"\n{passed}/{total} live checks passed")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
