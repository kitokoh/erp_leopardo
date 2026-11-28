"""
Live verification of the proforma module and the newly gated modules.

Runs against a real uvicorn server (http://127.0.0.1:8000) on a real
Alembic-migrated database, with real JWT tokens obtained through /api/token.

Every check prints PASS/FAIL; the script exits non-zero if any check fails.
"""

import os
import sys
import uuid

import requests

BASE = "http://127.0.0.1:8000"
DB_PATH = "/tmp/live.db"

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

results = []


def check(name, condition, detail=""):
    results.append((name, bool(condition), detail))
    print(f"{'PASS' if condition else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))


def seed_users():
    """Creates one user per role directly in the database."""
    from app.db.session_manager import session_manager
    from app.models.db.clients.client import Client
    from app.models.db.misc.companies import Company
    from app.models.db.users.user import User
    from app.utils.auth import hash_password

    session_manager.engine = None
    session_manager.SessionLocal = None
    session_manager.initialize_engine_and_session(DB_PATH)
    session = session_manager.get_session()

    from app.db.seeders.production_status_seeder import seed_production_statuses
    from app.models.db.users.role import Role

    seed_production_statuses(db=session)

    # ``User.role`` is a relationship to the ``roles`` table, not a string
    # column: the role must be resolved to a Role row first.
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

    # --- 1. The proforma router is registered and reachable ---
    r = requests.get(f"{BASE}/api/proformas", headers=admin, timeout=20)
    check("GET /api/proformas (admin) -> 200", r.status_code == 200, str(r.status_code))

    # --- 2. Creation with server-side totals ---
    payload = {
        "client_id": client_id, "company_id": company_id, "currency": "EUR",
        "items": [
            {"description": "Prestation A", "quantity": 2, "unit_price": 100.0},
            {"description": "Prestation B", "quantity": 1, "unit_price": 50.0},
        ],
        "vat_rate_percentage": 20.0, "discount_rate_percentage": 0.0,
    }
    r = requests.post(f"{BASE}/api/proformas", json=payload, headers=admin, timeout=30)
    check("POST /api/proformas (admin) -> 201", r.status_code == 201, str(r.status_code))
    proforma = r.json() if r.status_code == 201 else {}
    check("totals computed server-side (250 / 50 / 300)",
          proforma.get("subtotal_amount") == 250.0
          and proforma.get("vat_amount") == 50.0
          and proforma.get("grand_total_amount") == 300.0,
          f"{proforma.get('subtotal_amount')}/{proforma.get('vat_amount')}/{proforma.get('grand_total_amount')}")
    check("items persisted (2)", len(proforma.get("items", [])) == 2,
          str(len(proforma.get("items", []))))

    # --- 3. Persistence is real: read it back ---
    if proforma.get("id"):
        r = requests.get(f"{BASE}/api/proformas/{proforma['id']}", headers=admin, timeout=20)
        check("GET /api/proformas/{id} -> 200 with 2 items",
              r.status_code == 200 and len(r.json().get("items", [])) == 2,
              str(r.status_code))

    # --- 4. Access gates ---
    r = requests.post(f"{BASE}/api/proformas", json=payload, headers=readonly, timeout=20)
    check("read_only_user POST /api/proformas -> 403", r.status_code == 403, str(r.status_code))
    check("403 carries the module code",
          r.status_code == 403 and r.json().get("detail", {}).get("code") == "proformas_write_forbidden",
          str(r.json().get("detail", {}).get("code")) if r.status_code == 403 else "")

    r = requests.post(f"{BASE}/api/proformas", json=payload, headers=operator, timeout=20)
    check("Operator POST /api/proformas -> 403 (financial)", r.status_code == 403, str(r.status_code))

    r = requests.post(f"{BASE}/api/proformas", json=payload, headers=standard, timeout=20)
    check("standard_user POST /api/proformas -> 403", r.status_code == 403, str(r.status_code))

    r = requests.get(f"{BASE}/api/proformas", headers=readonly, timeout=20)
    check("read_only_user GET /api/proformas -> 200", r.status_code == 200, str(r.status_code))

    # --- 5. Lifecycle ---
    if proforma.get("id"):
        r = requests.put(f"{BASE}/api/proformas/{proforma['id']}/status",
                         json={"status": "sent"}, headers=admin, timeout=20)
        check("PUT status -> sent, sent_date set",
              r.status_code == 200 and r.json().get("sent_date") is not None,
              str(r.status_code))

        r = requests.put(f"{BASE}/api/proformas/{proforma['id']}/status",
                         json={"status": "teleported"}, headers=admin, timeout=20)
        check("unknown status -> 400", r.status_code == 400, str(r.status_code))

        r = requests.post(f"{BASE}/api/proformas/{proforma['id']}/generate-invoice",
                          headers=admin, timeout=30)
        check("generate-invoice on a non-accepted proforma -> 409",
              r.status_code == 409, str(r.status_code))

    # --- 6. Pagination and filters in SQL ---
    # A second proforma, so the page can be smaller than the total.
    requests.post(f"{BASE}/api/proformas", json=payload, headers=admin, timeout=30)

    r = requests.get(f"{BASE}/api/proformas", params={"limit": 1, "skip": 0},
                     headers=admin, timeout=20)
    body = r.json() if r.status_code == 200 else {}
    check("pagination: count=1, total>=1, has_more",
          body.get("count") == 1 and body.get("total", 0) >= 1 and body.get("has_more") is True,
          f"count={body.get('count')} total={body.get('total')} has_more={body.get('has_more')}")

    r = requests.get(f"{BASE}/api/proformas", params={"status": "nonsense"},
                     headers=admin, timeout=20)
    check("unknown status filter -> 400", r.status_code == 400, str(r.status_code))

    # --- 7. The four newly gated modules ---
    r = requests.get(f"{BASE}/api/templates", headers=readonly, timeout=20)
    check("read_only_user GET /api/templates -> 200", r.status_code == 200, str(r.status_code))

    r = requests.post(f"{BASE}/api/templates/visibility_settings",
                      json={"preferences": []}, headers=operator, timeout=20)
    check("Operator POST /api/templates/visibility_settings -> 403",
          r.status_code == 403, str(r.status_code))

    r = requests.get(f"{BASE}/hr-reports/headcount-by-department", headers=readonly, timeout=20)
    check("read_only_user GET /hr-reports/headcount-by-department -> 200",
          r.status_code == 200, str(r.status_code))

    r = requests.get(f"{BASE}/performance/review-cycles/", headers=readonly, timeout=20)
    check("read_only_user GET /performance/review-cycles/ -> 200",
          r.status_code == 200, str(r.status_code))

    r = requests.post(f"{BASE}/performance/review-cycles/",
                      json={"name": f"Live {uuid.uuid4().hex[:6]}",
                            "start_date": "2026-01-01", "end_date": "2026-12-31"},
                      headers=readonly, timeout=20)
    check("read_only_user POST /performance/review-cycles/ -> 403",
          r.status_code == 403, str(r.status_code))

    r = requests.post(f"{BASE}/api/documents/generate",
                      json={"template_id": 999999, "client_id": client_id,
                            "company_id": company_id, "target_language_code": "fr"},
                      headers=readonly, timeout=20)
    check("read_only_user POST /api/documents/generate -> 403", r.status_code == 403, str(r.status_code))

    r = requests.post(f"{BASE}/api/documents/generate",
                      json={"template_id": 999999, "client_id": client_id,
                            "company_id": company_id, "target_language_code": "fr"},
                      headers=operator, timeout=20)
    check("Operator POST /api/documents/generate -> not 403 (gate open)",
          r.status_code != 403, str(r.status_code))

    # --- 8. Authentication ---
    r = requests.get(f"{BASE}/api/proformas", timeout=20)
    check("GET /api/proformas without token -> 401", r.status_code == 401, str(r.status_code))

    # --- 9. The production flow still works (non-regression, live) ---
    r = requests.get(f"{BASE}/api/production/orders", headers=admin, timeout=20)
    check("GET /api/production/orders -> 200 (production flow intact)",
          r.status_code == 200, str(r.status_code))

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"\n{passed}/{total} live checks passed")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
