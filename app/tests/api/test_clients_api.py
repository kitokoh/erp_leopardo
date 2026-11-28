"""
HTTP integration tests for the client module and the production/client link.

These drive the real FastAPI app through ``TestClient`` against a real,
Alembic-migrated SQLite database, so they exercise the whole stack: routing,
the access gates, Pydantic validation, the service layer, the CRUD layer and the
schema.

What they prove
---------------
* A client can be registered, read, listed, updated and soft-deleted over HTTP
  — the flow that previously only existed in the desktop GUI.
* The production module's ``client_id`` validation is real: an order for an
  unknown client is refused, an order for a registered client is accepted, and
  an order for a *soft-deleted* client is refused.
* The access gates on the client module behave like the production ones.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/api/test_clients_api.py -q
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
    db_path = str(tmp_path_factory.mktemp("clientsapi") / "test.db")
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

    # Seed: statuses (the API lifespan does this in production) and a user.
    from app.db.seeders.production_status_seeder import seed_production_statuses
    from app.models.db.users.user import User
    from app.utils.auth import hash_password

    session = session_manager.get_session()
    try:
        seed_production_statuses(db=session)

        user = User(
            user_id=str(uuid.uuid4()), username="clientsapi", email="clientsapi@test.com",
            hashed_password=hash_password("x"), full_name="Clients API", is_active=True,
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
            username="clientsapi", email="clientsapi@test.com", full_name="Clients API",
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
    payload = {"client_name": name, **extra}
    response = client.post("/api/clients", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


# --------------------------------------------------------------------------- #
# Client CRUD over HTTP
# --------------------------------------------------------------------------- #
def test_register_and_read_a_client(client):
    created = _register(
        client, "Boulangerie Martin", company_name="Martin SARL",
        project_identifier="MART", category="producteur",
        primary_need_description="Produit ses propres pains",
    )
    assert created["client_id"]
    assert created["client_name"] == "Boulangerie Martin"
    assert created["category"] == "producteur"
    # The creator is the authenticated user, never a value from the body.
    assert created["created_by_user_id"] == client.user_id
    # The CRUD creates the client's folder, so the client is immediately usable.
    assert created["default_base_folder_path"]

    fetched = client.get(f"/api/clients/{created['client_id']}")
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["client_name"] == "Boulangerie Martin"


def test_creator_cannot_be_spoofed(client):
    """A caller must not be able to attribute a client to another user."""
    response = client.post("/api/clients", json={
        "client_name": "Spoofed", "created_by_user_id": "someone-else",
    })
    assert response.status_code == 201, response.text
    assert response.json()["created_by_user_id"] == client.user_id


def test_blank_client_name_is_rejected(client):
    response = client.post("/api/clients", json={"client_name": "   "})
    assert response.status_code == 422, response.text


def test_duplicate_project_identifier_is_rejected(client):
    _register(client, "Premier", project_identifier="DUPL")
    response = client.post("/api/clients", json={
        "client_name": "Second", "project_identifier": "DUPL",
    })
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "duplicate_project_identifier"


def test_update_client(client):
    created = _register(client, "A Renommer", project_identifier="REN1")

    response = client.patch(f"/api/clients/{created['client_id']}", json={
        "client_name": "Renomme", "notes": "Appelle le mardi",
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["client_name"] == "Renomme"
    assert body["notes"] == "Appelle le mardi"
    # Untouched fields are preserved.
    assert body["project_identifier"] == "REN1"


def test_update_with_empty_payload_returns_current_state(client):
    created = _register(client, "Sans Changement")
    response = client.patch(f"/api/clients/{created['client_id']}", json={})
    assert response.status_code == 200, response.text
    assert response.json()["client_name"] == "Sans Changement"


def test_update_unknown_client_is_404(client):
    response = client.patch("/api/clients/does-not-exist", json={"client_name": "x"})
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "client_not_found"


def test_soft_delete_hides_the_client(client):
    created = _register(client, "A Supprimer")
    client_id = created["client_id"]

    response = client.delete(f"/api/clients/{client_id}")
    assert response.status_code == 200, response.text
    assert response.json()["deleted"] is True

    # Hidden from the default read...
    assert client.get(f"/api/clients/{client_id}").status_code == 404
    # ...but still readable when explicitly asked for, so history is not lost.
    assert client.get(f"/api/clients/{client_id}",
                      params={"include_deleted": True}).status_code == 200

    # Deleting twice is a 404, not a silent success.
    assert client.delete(f"/api/clients/{client_id}").status_code == 404


def test_list_clients_pagination_and_filters(client):
    for i in range(5):
        _register(client, f"Page Client {i}", category="grossiste")

    page = client.get("/api/clients", params={
        "search": "Page Client", "skip": 0, "limit": 2,
    }).json()
    assert page["total"] == 5, page
    assert page["count"] == 2
    assert page["has_more"] is True

    last = client.get("/api/clients", params={
        "search": "Page Client", "skip": 4, "limit": 2,
    }).json()
    assert last["count"] == 1
    assert last["has_more"] is False

    by_category = client.get("/api/clients", params={
        "search": "Page Client", "category": "producteur",
    }).json()
    assert by_category["total"] == 0

    # A status id nobody has must return an empty page, not the whole table.
    empty = client.get("/api/clients", params={"status_id": 999_999}).json()
    assert empty["clients"] == []
    assert empty["total"] == 0


def test_search_clients_by_name(client):
    created = _register(client, "Recherche Unique SARL")
    found = client.get("/api/clients/search", params={"q": "recherche unique"}).json()
    assert [c["client_id"] for c in found] == [created["client_id"]]


# --------------------------------------------------------------------------- #
# The production <-> client link
# --------------------------------------------------------------------------- #
def test_production_order_accepts_a_registered_client(client):
    created = _register(client, "Client Production", project_identifier="CPRO")

    response = client.post("/api/production/orders", json={
        "project_name": "PO-CLIENT-OK", "client_id": created["client_id"],
        "steps": ["Conception", "Fabrication"],
    })
    assert response.status_code == 201, response.text
    order_id = response.json()["project_id"]
    assert response.json()["client_id"] == created["client_id"]

    client.delete(f"/api/production/orders/{order_id}")


def test_production_order_rejects_an_unknown_client(client):
    response = client.post("/api/production/orders", json={
        "project_name": "PO-CLIENT-KO", "client_id": "00000000-0000-0000-0000-000000000000",
    })
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "unknown_client"


def test_production_order_rejects_a_soft_deleted_client(client):
    """A deleted client must not be able to receive new production orders."""
    created = _register(client, "Client Supprime")
    client.delete(f"/api/clients/{created['client_id']}")

    response = client.post("/api/production/orders", json={
        "project_name": "PO-CLIENT-DELETED", "client_id": created["client_id"],
    })
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "unknown_client"


# --------------------------------------------------------------------------- #
# Access gates
# --------------------------------------------------------------------------- #
def test_read_only_role_cannot_register_a_client(client, as_role):
    as_role("read_only_user")
    response = client.post("/api/clients", json={"client_name": "Interdit"})
    assert response.status_code == 403, response.text
    assert response.json()["detail"]["code"] == "clients_write_forbidden"


def test_standard_user_reads_but_does_not_write_clients(client, as_role):
    created = _register(client, "Lecture Seule")

    as_role("standard_user")
    assert client.get("/api/clients").status_code == 200
    assert client.get(f"/api/clients/{created['client_id']}").status_code == 200
    assert client.post("/api/clients", json={"client_name": "Non"}).status_code == 403
    assert client.patch(f"/api/clients/{created['client_id']}",
                        json={"client_name": "Non"}).status_code == 403
    assert client.delete(f"/api/clients/{created['client_id']}").status_code == 403

    as_role("Administrator")
    client.delete(f"/api/clients/{created['client_id']}")


def test_operator_can_register_a_client(client, as_role):
    """Operator is the shop-floor role: it must be able to register a customer."""
    as_role("Operator")
    created = _register(client, "Client Operateur")
    assert client.patch(f"/api/clients/{created['client_id']}",
                        json={"notes": "ok"}).status_code == 200
    assert client.delete(f"/api/clients/{created['client_id']}").status_code == 200


def test_unknown_role_is_refused_on_clients(client, as_role):
    as_role("some_unseeded_role")
    assert client.get("/api/clients").status_code == 403
    assert client.get("/api/clients/search", params={"q": "x"}).status_code == 403
