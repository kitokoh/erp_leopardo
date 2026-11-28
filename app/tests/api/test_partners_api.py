"""
HTTP integration tests for the partner module and the multi-module access gates.

These drive the real FastAPI app through ``TestClient`` against a real,
Alembic-migrated SQLite database, so they exercise the whole stack: routing, the
access gates, Pydantic validation, the service layer, the CRUD layer and the
schema.

What they prove
---------------
* A partner can be registered, read, listed, updated and deleted over HTTP — the
  flow that previously existed only in the PyQt5 dialogs (there was no partner
  API at all).
* The listing paginates and filters **in SQL**: ``total`` counts every matching
  row, ``count`` is the page size, ``has_more`` is consistent.
* The access gates behave per module: ``read_only_user`` reads but cannot write,
  ``Operator`` writes the operational modules, and the accounting / HR / finance
  modules refuse it.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/api/test_partners_api.py -q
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
    db_path = str(tmp_path_factory.mktemp("partnersapi") / "test.db")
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
    from app.models.db.users.user import User
    from app.utils.auth import hash_password

    session = session_manager.get_session()
    try:
        seed_production_statuses(db=session)
        user = User(
            user_id=str(uuid.uuid4()), username="partnersapi", email="partnersapi@test.com",
            hashed_password=hash_password("x"), full_name="Partners API", is_active=True,
        )
        session.add(user)
        session.commit()
        user_id = user.user_id
    finally:
        session.close()

    from app.api.main import app
    from app.api.auth import get_current_active_user
    from app.api.models import UserInDB
    from app.db.session_manager import get_db as get_db_dependency

    async def _override_user():
        return UserInDB(
            username="partnersapi", email="partnersapi@test.com", full_name="Partners API",
            role=_CURRENT_ROLE["value"], is_active=True, user_id=user_id,
        )

    def _override_get_db():
        db = session_manager.get_session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_current_active_user] = _override_user
    app.dependency_overrides[get_db_dependency] = _override_get_db

    # The cursor-based CRUD layer opens a raw sqlite3 connection from the
    # module-level config. Point that at the same file.
    import app.db.connection as _connection
    _connection._db_config = {"database_type": "sqlite", "database_path": db_path}

    with TestClient(app) as test_client:
        test_client.user_id = user_id  # type: ignore[attr-defined]
        yield test_client

    app.dependency_overrides.clear()


def _register(client, name, **extra):
    payload = {"partner_name": name, **extra}
    response = client.post("/api/partners", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


# --------------------------------------------------------------------------- #
# Partner CRUD over HTTP
# --------------------------------------------------------------------------- #
def test_register_and_read_a_partner(client):
    created = _register(
        client, "Fournisseur Acier SARL", partner_type="supplier",
        email=f"acier_{uuid.uuid4().hex[:6]}@test.com", status="Active",
        services_offered="Tôle, profilés",
    )
    assert created["partner_id"]
    assert created["partner_name"] == "Fournisseur Acier SARL"
    assert created["partner_type"] == "supplier"

    fetched = client.get(f"/api/partners/{created['partner_id']}")
    assert fetched.status_code == 200
    assert fetched.json()["partner_id"] == created["partner_id"]


def test_partner_name_is_required_and_trimmed(client):
    assert client.post("/api/partners", json={"partner_name": "   "}).status_code == 422
    assert client.post("/api/partners", json={}).status_code == 422

    created = _register(client, "  Espaces Autour  ")
    assert created["partner_name"] == "Espaces Autour"


def test_unknown_partner_is_404(client):
    assert client.get("/api/partners/does-not-exist").status_code == 404
    assert client.patch("/api/partners/does-not-exist", json={"status": "Active"}).status_code == 404
    assert client.delete("/api/partners/does-not-exist").status_code == 404


def test_duplicate_email_is_refused(client):
    email = f"dup_{uuid.uuid4().hex[:6]}@test.com"
    _register(client, "Premier Partenaire", email=email)

    response = client.post("/api/partners", json={"partner_name": "Second Partenaire", "email": email})
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "duplicate_partner_email"


def test_unknown_category_is_refused(client):
    response = client.post(
        "/api/partners", json={"partner_name": "Catégorie Inconnue", "partner_category_id": 999999}
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "unknown_partner_category"


def test_update_partner(client):
    created = _register(client, "Partenaire À Modifier", status="Active")
    updated = client.patch(
        f"/api/partners/{created['partner_id']}",
        json={"status": "Inactive", "notes": "Contrat suspendu"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["status"] == "Inactive"
    assert updated.json()["notes"] == "Contrat suspendu"
    # An untouched field keeps its value.
    assert updated.json()["partner_name"] == "Partenaire À Modifier"


def test_delete_partner(client):
    created = _register(client, "Partenaire À Supprimer")
    deleted = client.delete(f"/api/partners/{created['partner_id']}")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted"] is True
    assert client.get(f"/api/partners/{created['partner_id']}").status_code == 404


def test_partner_categories(client):
    name = f"Categorie {uuid.uuid4().hex[:6]}"
    created = client.post("/api/partners/categories", json={"category_name": name})
    assert created.status_code == 201, created.text
    category_id = created.json()["partner_category_id"]

    # Creating the same category again reuses it rather than duplicating it.
    again = client.post("/api/partners/categories", json={"category_name": name})
    assert again.status_code == 201
    assert again.json()["partner_category_id"] == category_id

    listed = client.get("/api/partners/categories")
    assert listed.status_code == 200
    assert any(c["partner_category_id"] == category_id for c in listed.json())

    # A partner can be attached to it, and the name is joined back.
    partner = _register(client, "Partenaire Catégorisé", partner_category_id=category_id)
    assert partner["partner_category_id"] == category_id
    assert partner["partner_category_name"] == name

    # A category still in use cannot be deleted: the foreign key refuses it, and
    # the API reports the real reason (a conflict) rather than a generic error.
    in_use = client.delete(f"/api/partners/categories/{category_id}")
    assert in_use.status_code == 409, in_use.text
    assert in_use.json()["detail"]["code"] == "partner_category_in_use"

    # Once the partner is gone, the category can be removed.
    assert client.delete(f"/api/partners/{partner['partner_id']}").status_code == 200
    assert client.delete(f"/api/partners/categories/{category_id}").status_code == 200
    assert client.delete(f"/api/partners/categories/{category_id}").status_code == 404


# --------------------------------------------------------------------------- #
# Pagination and filters, applied in SQL
# --------------------------------------------------------------------------- #
def test_listing_paginates_in_sql(client):
    marker = uuid.uuid4().hex[:8]
    for index in range(3):
        _register(client, f"Pagine {marker} {index}", status="Active")

    page = client.get("/api/partners", params={"search": f"Pagine {marker}", "limit": 2, "skip": 0})
    assert page.status_code == 200, page.text
    body = page.json()
    assert body["total"] == 3
    assert body["count"] == 2
    assert body["limit"] == 2
    assert body["skip"] == 0
    assert body["has_more"] is True

    second = client.get("/api/partners", params={"search": f"Pagine {marker}", "limit": 2, "skip": 2})
    assert second.json()["count"] == 1
    assert second.json()["has_more"] is False


def test_listing_filters_by_status_and_type(client):
    marker = uuid.uuid4().hex[:8]
    _register(client, f"Filtre {marker} A", status="Active", partner_type="supplier")
    _register(client, f"Filtre {marker} B", status="Inactive", partner_type="subcontractor")

    by_status = client.get("/api/partners", params={"search": f"Filtre {marker}", "status": "Inactive"})
    assert by_status.json()["total"] == 1
    assert by_status.json()["partners"][0]["status"] == "Inactive"

    by_type = client.get("/api/partners", params={"search": f"Filtre {marker}", "partner_type": "supplier"})
    assert by_type.json()["total"] == 1
    assert by_type.json()["partners"][0]["partner_type"] == "supplier"


def test_search_endpoint(client):
    marker = uuid.uuid4().hex[:8]
    _register(client, f"Recherche {marker} Unique")
    found = client.get("/api/partners/search", params={"q": f"Recherche {marker}"})
    assert found.status_code == 200
    assert len(found.json()) == 1


# --------------------------------------------------------------------------- #
# Access gates
# --------------------------------------------------------------------------- #
def test_read_only_user_can_read_but_not_write_partners(client, as_role):
    as_role("read_only_user")
    assert client.get("/api/partners").status_code == 200
    assert client.post("/api/partners", json={"partner_name": "Refusé"}).status_code == 403


def test_operator_can_write_partners(client, as_role):
    as_role("Operator")
    created = _register(client, f"Partenaire Opérateur {uuid.uuid4().hex[:6]}")
    assert created["partner_id"]


def test_unknown_role_is_refused(client, as_role):
    as_role("role_qui_nexiste_pas")
    assert client.get("/api/partners").status_code == 403


def test_operator_cannot_write_accounting(client, as_role):
    """Accounting documents are administrator-only, unlike the operational modules."""
    as_role("Operator")
    assert client.get("/accounting/fiscal-years/").status_code == 200
    response = client.post(
        "/accounting/fiscal-years/",
        json={"name": f"FY{uuid.uuid4().hex[:6]}", "start_date": "2031-01-01", "end_date": "2031-12-31"},
    )
    assert response.status_code == 403, response.text


def test_operator_cannot_write_recruitment(client, as_role):
    """Hiring is not an atelier operation."""
    as_role("Operator")
    assert client.get("/recruitment/job-openings/").status_code == 200
    response = client.post(
        "/recruitment/job-openings/",
        json={"title": "Refusé", "description": "x", "department": "y"},
    )
    assert response.status_code == 403, response.text


def test_operator_cannot_write_invoices(client, as_role):
    as_role("Operator")
    assert client.get("/api/v1/payments/invoices/").status_code == 200
    assert client.post("/api/v1/payments/invoices/", json={}).status_code == 403
