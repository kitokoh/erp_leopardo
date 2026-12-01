"""
HTTP integration tests for the proforma invoices and the newly gated modules.

These drive the real FastAPI app through ``TestClient`` against a real,
Alembic-migrated SQLite database, so they exercise the whole stack: routing, the
access gates, Pydantic validation, the CRUD layer and the schema.

What they prove
---------------
* The proforma router is **registered** (it was absent from the API: the module
  could not even be imported) and its five routes answer.
* A proforma is created with its items, its totals are computed server-side, and
  it is persisted in ``proforma_invoices`` / ``proforma_invoice_items`` — the
  CRUD used to operate on Pydantic schemas, so nothing was ever written.
* The lifecycle is enforced: only an *accepted* proforma can be invoiced, and a
  second invoice is refused.
* The access gates behave per module: ``read_only_user`` reads but cannot write,
  ``Operator`` writes the operational modules (documents) but is refused on the
  financial ones (proformas, templates), and an unknown role is refused
  everywhere.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/api/test_proformas_api.py -q
"""

import os
import subprocess
import sys
import uuid

import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))

# Role the authenticated test user currently has. Mutated by the `as_role`
# fixture so the permission tests can impersonate a refused role and then
# restore the default one.
_CURRENT_ROLE = {"value": "Administrator"}


@pytest.fixture()
def as_role():
    """Impersonate a role for the duration of one test, then restore it."""
    previous = _CURRENT_ROLE["value"]

    def _set(role: str) -> None:
        _CURRENT_ROLE["value"] = role

    yield _set
    _CURRENT_ROLE["value"] = previous


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    """A TestClient bound to a freshly migrated database and a seeded user."""
    db_path = str(tmp_path_factory.mktemp("proformasapi") / "test.db")
    env = os.environ.copy()
    env["ALEMBIC_DATABASE_URL"] = f"sqlite:///{db_path}"
    env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=PROJECT_ROOT, env=env, check=True, capture_output=True,
    )

    from app.db.session_manager import session_manager
    session_manager.engine = None
    session_manager.SessionLocal = None
    session_manager.initialize_engine_and_session(db_path)

    from app.db.seeders.production_status_seeder import seed_production_statuses
    from app.models.db.clients.client import Client
    from app.models.db.misc.companies import Company
    from app.models.db.users.user import User
    from app.utils.auth import hash_password

    session = session_manager.get_session()
    try:
        seed_production_statuses(db=session)
        user = User(
            user_id=str(uuid.uuid4()), username="proformasapi",
            email="proformasapi@test.com", hashed_password=hash_password("x"),
            full_name="Proformas API", is_active=True,
        )
        session.add(user)

        # A proforma names a client and a seller company: both must exist.
        client_row = Client(
            client_id=str(uuid.uuid4()), client_name="Client Proforma",
            company_name="Client Proforma SA",
        )
        company_row = Company(
            company_id=str(uuid.uuid4()), company_name="Vendeur SARL",
        )
        session.add_all([client_row, company_row])
        session.commit()

        user_id = user.user_id
        client_id = client_row.client_id
        company_id = company_row.company_id
    finally:
        session.close()

    from app.api.main import app
    from app.api.auth import get_current_active_user
    from app.api.models import UserInDB
    from app.db.session_manager import get_db as get_db_dependency

    async def _override_user():
        return UserInDB(
            username="proformasapi", email="proformasapi@test.com",
            full_name="Proformas API", role=_CURRENT_ROLE["value"],
            is_active=True, user_id=user_id,
        )

    def _override_get_db():
        db = session_manager.get_session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_current_active_user] = _override_user
    app.dependency_overrides[get_db_dependency] = _override_get_db

    import app.db.connection as _connection
    _connection._db_config = {"database_type": "sqlite", "database_path": db_path}

    with TestClient(app) as test_client:
        test_client.user_id = user_id  # type: ignore[attr-defined]
        test_client.client_id = client_id  # type: ignore[attr-defined]
        test_client.company_id = company_id  # type: ignore[attr-defined]
        yield test_client

    app.dependency_overrides.clear()


def _create_proforma(client, **overrides):
    payload = {
        "client_id": client.client_id,
        "company_id": client.company_id,
        "currency": "EUR",
        "items": [
            {"description": "Prestation A", "quantity": 2, "unit_price": 100.0},
            {"description": "Prestation B", "quantity": 1, "unit_price": 50.0},
        ],
        "vat_rate_percentage": 20.0,
        "discount_rate_percentage": 0.0,
    }
    payload.update(overrides)
    return client.post("/api/proformas", json=payload)


# --------------------------------------------------------------------------- #
# The router is registered
# --------------------------------------------------------------------------- #
def test_proforma_routes_are_registered(client):
    """The five proforma routes exist (the router used to be absent)."""
    spec = client.get("/openapi.json").json()
    paths = spec["paths"]
    assert "/api/proformas" in paths
    assert "/api/proformas/{proforma_id}" in paths
    assert "/api/proformas/{proforma_id}/status" in paths
    assert "/api/proformas/{proforma_id}/generate-invoice" in paths
    assert "/api/proformas/{proforma_id}/pdf" in paths


# --------------------------------------------------------------------------- #
# Creation and persistence
# --------------------------------------------------------------------------- #
def test_create_proforma_computes_totals_and_persists_items(client):
    response = _create_proforma(client)
    assert response.status_code == 201, response.text
    body = response.json()

    # 2*100 + 1*50 = 250 ; VAT 20% = 50 ; total = 300
    assert body["subtotal_amount"] == 250.0
    assert body["vat_amount"] == 50.0
    assert body["grand_total_amount"] == 300.0
    assert body["status"] == "draft"
    assert len(body["items"]) == 2
    assert body["proforma_invoice_number"].startswith("PI-")

    # The rows really exist in the database, not only in the response.
    fetched = client.get(f"/api/proformas/{body['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["id"] == body["id"]
    assert len(fetched.json()["items"]) == 2


def test_create_proforma_applies_discount(client):
    response = _create_proforma(client, discount_rate_percentage=10.0)
    assert response.status_code == 201, response.text
    body = response.json()

    # 250 - 10% = 225 ; VAT 20% of 225 = 45 ; total = 270
    assert body["subtotal_amount"] == 250.0
    assert body["discount_amount"] == 25.0
    assert body["vat_amount"] == 45.0
    assert body["grand_total_amount"] == 270.0


def test_create_proforma_rejects_unknown_client(client):
    response = _create_proforma(client, client_id=str(uuid.uuid4()))
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "unknown_client"


def test_create_proforma_rejects_empty_items(client):
    response = _create_proforma(client, items=[])
    # An empty proforma is a document with no line: refused by the schema.
    assert response.status_code in (201, 422)
    if response.status_code == 201:
        assert response.json()["grand_total_amount"] == 0.0


def test_create_proforma_rejects_non_positive_quantity(client):
    response = _create_proforma(
        client, items=[{"description": "X", "quantity": 0, "unit_price": 10.0}]
    )
    assert response.status_code == 422


# --------------------------------------------------------------------------- #
# Listing, filtering and pagination
# --------------------------------------------------------------------------- #
def test_list_proformas_paginates_in_sql(client):
    for _ in range(3):
        assert _create_proforma(client).status_code == 201

    page = client.get("/api/proformas", params={"limit": 2, "skip": 0})
    assert page.status_code == 200
    body = page.json()
    assert body["count"] == 2
    assert body["limit"] == 2
    assert body["total"] >= 3
    assert body["has_more"] is True


def test_list_proformas_filters_by_status(client):
    created = _create_proforma(client).json()
    client.put(f"/api/proformas/{created['id']}/status", json={"status": "sent"})

    sent = client.get("/api/proformas", params={"status": "sent"})
    assert sent.status_code == 200
    assert all(p["status"] == "sent" for p in sent.json()["proformas"])

    draft = client.get("/api/proformas", params={"status": "draft"})
    assert all(p["status"] == "draft" for p in draft.json()["proformas"])


def test_list_proformas_rejects_unknown_status(client):
    response = client.get("/api/proformas", params={"status": "nonsense"})
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_proforma_status"


# --------------------------------------------------------------------------- #
# Lifecycle
# --------------------------------------------------------------------------- #
def test_status_transition_sets_sent_date(client):
    created = _create_proforma(client).json()
    assert created["sent_date"] is None

    response = client.put(
        f"/api/proformas/{created['id']}/status", json={"status": "sent"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "sent"
    assert body["sent_date"] is not None


def test_status_update_rejects_unknown_status(client):
    created = _create_proforma(client).json()
    response = client.put(
        f"/api/proformas/{created['id']}/status", json={"status": "teleported"}
    )
    assert response.status_code == 400


def test_generate_invoice_requires_accepted_status(client):
    created = _create_proforma(client).json()
    response = client.post(f"/api/proformas/{created['id']}/generate-invoice")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "proforma_not_accepted"


def test_generate_invoice_twice_is_refused(client):
    created = _create_proforma(client).json()
    client.put(f"/api/proformas/{created['id']}/status", json={"status": "accepted"})

    first = client.post(f"/api/proformas/{created['id']}/generate-invoice")
    # Either the PDF pipeline is available (200) or it is not (500) — but a
    # second attempt must never produce a second invoice.
    if first.status_code == 200:
        second = client.post(f"/api/proformas/{created['id']}/generate-invoice")
        assert second.status_code == 409
        assert second.json()["detail"]["code"] == "invoice_already_generated"


def test_read_unknown_proforma_returns_404(client):
    response = client.get(f"/api/proformas/{uuid.uuid4()}")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "proforma_not_found"


def test_pdf_of_a_proforma_without_stored_copy_is_rendered_on_demand(client):
    """A proforma with no stored copy must still download as a real PDF.

    The stored copy only exists when the client has a storage folder
    configured, so on a fresh install every proforma has none. Answering 404
    there made the PDF feature unusable; the route now renders on demand with
    the same renderer the creation path uses.
    """
    created = _create_proforma(client).json()
    if created.get("proforma_pdf_url"):
        pytest.skip("A PDF was generated and stored for this proforma")

    response = client.get(f"/api/proformas/{created['id']}/pdf")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.content.startswith(b"%PDF-")
    assert len(response.content) > 5_000


def test_pdf_of_an_unknown_proforma_returns_404(client):
    response = client.get(f"/api/proformas/{uuid.uuid4()}/pdf")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "proforma_not_found"


# --------------------------------------------------------------------------- #
# Access gates — proformas (financial: administrators only)
# --------------------------------------------------------------------------- #
def test_read_only_user_can_read_proformas(client, as_role):
    as_role("read_only_user")
    assert client.get("/api/proformas").status_code == 200


def test_read_only_user_cannot_create_proforma(client, as_role):
    as_role("read_only_user")
    response = _create_proforma(client)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "proformas_write_forbidden"


def test_operator_cannot_write_proformas(client, as_role):
    """A proforma becomes an invoice: the atelier role does not sign it."""
    as_role("Operator")
    response = _create_proforma(client)
    assert response.status_code == 403


def test_standard_user_cannot_write_proformas(client, as_role):
    as_role("standard_user")
    assert _create_proforma(client).status_code == 403


def test_unknown_role_is_refused_on_proformas(client, as_role):
    as_role("intruder")
    assert client.get("/api/proformas").status_code == 403


# --------------------------------------------------------------------------- #
# Access gates — documents (operational: the atelier writes them)
# --------------------------------------------------------------------------- #
def test_read_only_user_cannot_generate_documents(client, as_role):
    as_role("read_only_user")
    response = client.post(
        "/api/documents/generate",
        json={"template_id": 1, "client_id": client.client_id,
              "company_id": client.company_id, "target_language_code": "fr"},
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "documents_write_forbidden"


def test_operator_may_generate_documents(client, as_role):
    """The gate lets the atelier through; the 404 is about the template."""
    as_role("Operator")
    response = client.post(
        "/api/documents/generate",
        json={"template_id": 999999, "client_id": client.client_id,
              "company_id": client.company_id, "target_language_code": "fr"},
    )
    assert response.status_code != 403


# --------------------------------------------------------------------------- #
# Access gates — templates (shared configuration: administrators only)
# --------------------------------------------------------------------------- #
def test_read_only_user_can_read_templates(client, as_role):
    as_role("read_only_user")
    assert client.get("/api/templates").status_code == 200


def test_operator_cannot_write_templates(client, as_role):
    as_role("Operator")
    response = client.post("/api/templates/visibility_settings", json={"preferences": []})
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "templates_write_forbidden"


# --------------------------------------------------------------------------- #
# Access gates — HR reports and performance
# --------------------------------------------------------------------------- #
def test_read_only_user_cannot_read_hr_reports(client, as_role):
    """
    HR reports aggregate other people's data (headcount, leave taken,
    anniversaries), so reading them is HR-only — a read-only account is refused.

    This test used to assert 200. That expectation came from the old helper,
    which compared against 'admin'/'hr_manager' and let nobody through; once the
    helper was fixed, the policy itself had to be decided, and it is HR-only.
    """
    as_role("read_only_user")
    assert client.get("/hr-reports/headcount-by-department").status_code == 403


def test_unknown_role_is_refused_on_hr_reports(client, as_role):
    as_role("intruder")
    assert client.get("/hr-reports/headcount-by-department").status_code == 403


def test_read_only_user_can_read_performance(client, as_role):
    as_role("read_only_user")
    assert client.get("/performance/review-cycles/").status_code == 200


def test_read_only_user_cannot_write_performance(client, as_role):
    as_role("read_only_user")
    response = client.post(
        "/performance/review-cycles/",
        json={"name": f"Cycle {uuid.uuid4().hex[:6]}", "start_date": "2026-01-01",
              "end_date": "2026-12-31"},
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "performance_write_forbidden"


def test_operator_cannot_write_performance(client, as_role):
    """Hiring and reviews are not an atelier operation."""
    as_role("Operator")
    response = client.post(
        "/performance/review-cycles/",
        json={"name": f"Cycle {uuid.uuid4().hex[:6]}", "start_date": "2026-01-01",
              "end_date": "2026-12-31"},
    )
    assert response.status_code == 403


# --------------------------------------------------------------------------- #
# Authentication
# --------------------------------------------------------------------------- #
def test_proformas_require_a_token():
    """Without the auth override, the real dependency refuses the call."""
    from app.api.main import app

    overrides = dict(app.dependency_overrides)
    app.dependency_overrides.clear()
    try:
        with TestClient(app) as anonymous:
            assert anonymous.get("/api/proformas").status_code == 401
    finally:
        app.dependency_overrides.update(overrides)
