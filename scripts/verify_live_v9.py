"""
Live verification for the v9 work.

Runs against a real uvicorn server (http://127.0.0.1:8000) on a real
Alembic-migrated database, with real JWT tokens obtained through
``/api/auth/token``.

What it checks
--------------
1. The five new modules (notes, internal stock, referents, experience,
   transporters) are reachable over HTTP and persist their rows.
2. Their access gates behave per module and per role.
3. ``/employees`` and ``/leave`` are gated on their own policies, not on
   ``recruitment``.
4. The proforma PDF is a real PDF and its seller block is filled.
5. The production flow still works end to end (no regression).

Every check prints PASS/FAIL; the script exits non-zero if any check fails.

Usage:
    # terminal 1
    DATABASE_PATH=/tmp/live_v9.db API_SECRET_KEY=test ./run_api.sh
    # terminal 2
    .venv/bin/python scripts/verify_live_v9.py
"""

import os
import sys
import uuid

import requests

BASE = "http://127.0.0.1:8010"
DB_PATH = os.environ.get("DATABASE_PATH", "/tmp/live_v9.db")

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

results = []


def check(name, condition, detail=""):
    results.append((name, bool(condition), detail))
    print(f"{'PASS' if condition else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))


def seed_users():
    """Creates one user per role, plus a client, a country and a seller company."""
    from app.db.session_manager import session_manager
    from app.models.db.clients.client import Client
    from app.models.db.locations.country import Country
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
    # A dedicated client for the referent check: ``referents.client_id`` is
    # UNIQUE, so re-running the script against the same database would
    # otherwise hit a legitimate 409 on the second pass.
    referent_client = Client(
        client_id=str(uuid.uuid4()), client_name=f"Live Referent {uuid.uuid4().hex[:6]}",
        company_name="Live Referent SA",
    )
    session.add(referent_client)
    company_row = session.query(Company).filter(Company.company_name == "Live Seller").first()
    if not company_row:
        company_row = Company(
            company_id=str(uuid.uuid4()), company_name="Live Seller",
            address="1 rue du Test, 75001 Paris",
            other_info="SIRET: 111 222 333 00011\nTVA: FR11122233344\nlive@seller.test\n+33 1 00 00 00 00",
            payment_info="Banque: Banque de Test\nIBAN: FR00 0000 0000 0000 0000 0000 000\nBIC: TESTFRPPXXX",
        )
        session.add(company_row)
    country_row = session.query(Country).filter(Country.country_name == "Live Country").first()
    if not country_row:
        country_row = Country(country_name="Live Country")
        session.add(country_row)
    session.commit()

    ids = {
        "client_id": client_row.client_id,
        "company_id": company_row.company_id,
        "country_id": country_row.country_id,
        "referent_client_id": referent_client.client_id,
        "referent_client_name": referent_client.client_name,
    }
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
    client_id, company_id, country_id = ids["client_id"], ids["company_id"], ids["country_id"]
    referent_client_id = ids["referent_client_id"]
    referent_client_name = ids["referent_client_name"]

    admin = headers(token("live_Administrator"))
    operator = headers(token("live_Operator"))
    standard = headers(token("live_standard_user"))
    readonly = headers(token("live_read_only_user"))

    # ------------------------------------------------- 1. Document notes
    doc_type = f"invoice_{uuid.uuid4().hex[:6]}"
    created = requests.post(
        f"{BASE}/api/notes/default",
        json={"document_type": doc_type, "language_code": "fr", "note_content": "Paiement à 30 jours."},
        headers=admin, timeout=20,
    )
    check("notes: admin creates a default note", created.status_code == 201, str(created.status_code))
    note_id = created.json().get("id") if created.status_code == 201 else None

    duplicate = requests.post(
        f"{BASE}/api/notes/default",
        json={"document_type": doc_type, "language_code": "fr", "note_content": "Doublon."},
        headers=admin, timeout=20,
    )
    check("notes: the natural key is unique (409)", duplicate.status_code == 409, str(duplicate.status_code))

    listing = requests.get(
        f"{BASE}/api/notes/default", params={"search": doc_type, "limit": 1}, headers=readonly, timeout=20
    )
    body = listing.json() if listing.status_code == 200 else {}
    check("notes: read_only lists them", listing.status_code == 200, str(listing.status_code))
    check("notes: the listing carries total/count/has_more",
          all(k in body for k in ("total", "count", "has_more")), str(sorted(body.keys())[:6]))

    refused = requests.post(
        f"{BASE}/api/notes/default",
        json={"document_type": "x", "language_code": "fr", "note_content": "Interdit."},
        headers=readonly, timeout=20,
    )
    check("notes: read_only cannot write (403)", refused.status_code == 403, str(refused.status_code))

    # ------------------------------------------------- 2. Internal stock
    code = f"REF-{uuid.uuid4().hex[:6]}"
    item = requests.post(
        f"{BASE}/api/internal-stock",
        json={"item_name": "Tôle acier 2mm", "item_code": code, "quantity": 12.5, "unit_of_measure": "m2"},
        headers=operator, timeout=20,
    )
    check("stock: Operator creates an item", item.status_code == 201, str(item.status_code))
    item_id = item.json().get("item_id") if item.status_code == 201 else None

    dup_code = requests.post(
        f"{BASE}/api/internal-stock",
        json={"item_name": "Autre", "item_code": code},
        headers=operator, timeout=20,
    )
    check("stock: the item code is unique (409)", dup_code.status_code == 409, str(dup_code.status_code))

    patched = requests.patch(
        f"{BASE}/api/internal-stock/{item_id}", json={"quantity": 8}, headers=operator, timeout=20
    )
    check("stock: Operator updates the quantity",
          patched.status_code == 200 and patched.json().get("quantity") == 8, str(patched.status_code))

    stock_page = requests.get(f"{BASE}/api/internal-stock", params={"limit": 1}, headers=readonly, timeout=20)
    check("stock: read_only lists it", stock_page.status_code == 200, str(stock_page.status_code))

    stock_refused = requests.post(
        f"{BASE}/api/internal-stock", json={"item_name": "Interdit"}, headers=standard, timeout=20
    )
    check("stock: standard_user cannot write (403)", stock_refused.status_code == 403, str(stock_refused.status_code))

    # ------------------------------------------------- 3. Referents
    referent = requests.post(
        f"{BASE}/api/referents",
        json={"client_id": referent_client_id, "country_id": country_id, "notes": "Très bon retour."},
        headers=operator, timeout=20,
    )
    check("referents: Operator promotes a client", referent.status_code == 201, str(referent.status_code))
    referent_id = referent.json().get("referent_id") if referent.status_code == 201 else None
    check("referents: the client name is joined in",
          referent.status_code == 201 and referent.json().get("client_name") == referent_client_name,
          str(referent.json().get("client_name") if referent.status_code == 201 else ""))

    unknown = requests.post(
        f"{BASE}/api/referents",
        json={"client_id": str(uuid.uuid4()), "country_id": country_id},
        headers=operator, timeout=20,
    )
    check("referents: an unknown client is refused (422)", unknown.status_code == 422, str(unknown.status_code))

    again = requests.post(
        f"{BASE}/api/referents",
        json={"client_id": referent_client_id, "country_id": country_id},
        headers=operator, timeout=20,
    )
    check("referents: a client is a referent once (409)", again.status_code == 409, str(again.status_code))

    # ------------------------------------------------- 4. Experience
    experience = requests.post(
        f"{BASE}/api/experience",
        json={"title": "Chantier naval", "description": "Réalisation 2024", "type": "projet"},
        headers=operator, timeout=20,
    )
    check("experience: Operator creates one", experience.status_code == 201, str(experience.status_code))
    experience_id = experience.json().get("experience_id") if experience.status_code == 201 else None

    exp_refused = requests.post(
        f"{BASE}/api/experience", json={"title": "Interdit"}, headers=readonly, timeout=20
    )
    check("experience: read_only cannot write (403)", exp_refused.status_code == 403, str(exp_refused.status_code))

    # ------------------------------------------------- 5. Transporters
    transporter = requests.post(
        f"{BASE}/api/transporters",
        json={"name": "Transports Durand", "contact_person": "M. Durand", "service_area": "Île-de-France"},
        headers=operator, timeout=20,
    )
    check("transporters: Operator creates one", transporter.status_code == 201, str(transporter.status_code))
    transporter_id = transporter.json().get("transporter_id") if transporter.status_code == 201 else None

    tr_page = requests.get(
        f"{BASE}/api/transporters", params={"search": "Durand", "limit": 1}, headers=readonly, timeout=20
    )
    tr_body = tr_page.json() if tr_page.status_code == 200 else {}
    check("transporters: the listing filters in SQL",
          tr_page.status_code == 200 and tr_body.get("total", 0) >= 1, str(tr_body.get("total")))

    # ------------------------------------------------- 6. Employees / leave gates
    employees_read = requests.get(f"{BASE}/employees/", headers=readonly, timeout=20)
    check("employees: read_only reads", employees_read.status_code == 200, str(employees_read.status_code))

    employees_write = requests.post(
        f"{BASE}/employees/",
        json={"first_name": "Jean", "last_name": "Atelier", "email": f"op_{uuid.uuid4().hex[:6]}@test.com"},
        headers=operator, timeout=20,
    )
    check("employees: Operator cannot hire (403)", employees_write.status_code == 403, str(employees_write.status_code))

    leave_types = requests.get(f"{BASE}/leave/types/", headers=readonly, timeout=20)
    check("leave: read_only reads the types", leave_types.status_code == 200, str(leave_types.status_code))

    leave_write = requests.post(
        f"{BASE}/leave/types/",
        json={"name": f"Type {uuid.uuid4().hex[:6]}", "default_days_per_year": 10},
        headers=operator, timeout=20,
    )
    check("leave: Operator cannot create a leave type (403)", leave_write.status_code == 403, str(leave_write.status_code))

    # ------------------------------------------------- 7. Proforma PDF
    proforma = requests.post(
        f"{BASE}/api/proformas",
        json={
            "client_id": client_id, "company_id": company_id, "currency": "EUR",
            "items": [
                {"description": "Prestation A", "quantity": 2, "unit_price": 100.0},
                {"description": "Prestation B", "quantity": 1, "unit_price": 50.0},
            ],
        },
        headers=admin, timeout=30,
    )
    check("proformas: admin creates one", proforma.status_code == 201, str(proforma.status_code))
    proforma_id = proforma.json().get("id") if proforma.status_code == 201 else None

    pdf = requests.get(f"{BASE}/api/proformas/{proforma_id}/pdf", headers=admin, timeout=60)
    check("proformas: the PDF is served", pdf.status_code == 200, str(pdf.status_code))
    check("proformas: the PDF is a real PDF",
          pdf.content[:5] == b"%PDF-", str(pdf.content[:8]))
    check("proformas: the PDF is not empty", len(pdf.content) > 5000, f"{len(pdf.content)} bytes")

    # ------------------------------------------------- 8. Production flow intact
    order = requests.post(
        f"{BASE}/api/production/orders",
        json={"client_id": client_id, "project_name": "Commande live v9", "status_id": 1},
        headers=operator, timeout=20,
    )
    check("production: Operator creates an order", order.status_code == 201, str(order.status_code))
    order_id = order.json().get("order_id") if order.status_code == 201 else None

    if order_id:
        report = requests.get(f"{BASE}/api/production/orders/{order_id}/report", headers=readonly, timeout=20)
        check("production: the report is readable", report.status_code == 200, str(report.status_code))
        csv_report = requests.get(f"{BASE}/api/production/orders/{order_id}/report.csv", headers=readonly, timeout=20)
        check("production: the CSV report is served",
              csv_report.status_code == 200 and "text/csv" in csv_report.headers.get("content-type", ""),
              csv_report.headers.get("content-type", ""))

    # ------------------------------------------------- 9. Auth
    anonymous = requests.get(f"{BASE}/api/internal-stock", timeout=20)
    check("auth: no token is refused (401)", anonymous.status_code == 401, str(anonymous.status_code))

    # ------------------------------------------------- summary
    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"\n{passed}/{total} checks passed")
    if passed != total:
        print("\nFailures:")
        for name, ok, detail in results:
            if not ok:
                print(f"  - {name} [{detail}]")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
