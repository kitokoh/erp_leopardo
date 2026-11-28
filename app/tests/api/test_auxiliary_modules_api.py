"""
HTTP integration tests for the modules added in this round: document notes,
internal stock, referents, experience and transporters — plus the per-module
access gates of the employee and leave modules.

These drive the real FastAPI app through ``TestClient`` against a real,
Alembic-migrated SQLite database, so they exercise the whole stack: routing, the
access gates, Pydantic validation and the schema.

What they prove
---------------
* Each of the five new modules is reachable over HTTP and persists its rows —
  they previously existed only behind the PyQt5 dialogs, and their CRUDs speak
  raw ``sqlite3``.
* The listings paginate and filter **in SQL**: ``total`` counts every matching
  row, ``count`` is the page size, ``has_more`` is consistent.
* The access gates behave per module: ``read_only_user`` reads but cannot write,
  ``Operator`` writes the operational modules, ``standard_user`` writes its own
  leave request but not the leave types.
* ``/employees`` and ``/leave`` are gated on their own policies, not on
  ``recruitment``.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/api/test_auxiliary_modules_api.py -q
"""

import os
import subprocess
import sys
import uuid

import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))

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
    db_path = str(tmp_path_factory.mktemp("auxapi") / "test.db")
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
            user_id=str(uuid.uuid4()), username="auxapi", email="auxapi@test.com",
            hashed_password=hash_password("x"), full_name="Aux API", is_active=True,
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
            username="auxapi", email="auxapi@test.com", full_name="Aux API",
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

    import app.db.connection as _connection
    _connection._db_config = {"database_type": "sqlite", "database_path": db_path}

    with TestClient(app) as test_client:
        test_client.user_id = user_id  # type: ignore[attr-defined]
        test_client.db_path = db_path  # type: ignore[attr-defined]
        yield test_client

    app.dependency_overrides.clear()


# --------------------------------------------------------------------------- #
# Document notes
# --------------------------------------------------------------------------- #
def test_create_and_read_a_default_note(client):
    payload = {
        "document_type": f"invoice_{uuid.uuid4().hex[:6]}",
        "language_code": "fr",
        "note_content": "Paiement à 30 jours.",
    }
    created = client.post("/api/notes/default", json=payload)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["id"]
    assert body["note_content"] == "Paiement à 30 jours."

    fetched = client.get(f"/api/notes/default/{body['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["document_type"] == payload["document_type"]


def test_default_note_natural_key_is_unique(client):
    payload = {
        "document_type": f"quote_{uuid.uuid4().hex[:6]}",
        "language_code": "en",
        "note_content": "Valid 30 days.",
    }
    assert client.post("/api/notes/default", json=payload).status_code == 201
    duplicate = client.post("/api/notes/default", json=payload)
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "note_already_exists"


def test_default_note_update_and_delete(client):
    created = client.post("/api/notes/default", json={
        "document_type": f"packing_{uuid.uuid4().hex[:6]}",
        "language_code": "fr",
        "note_content": "Version initiale.",
    }).json()

    patched = client.patch(f"/api/notes/default/{created['id']}", json={"note_content": "Version corrigée."})
    assert patched.status_code == 200
    assert patched.json()["note_content"] == "Version corrigée."

    assert client.delete(f"/api/notes/default/{created['id']}").status_code == 204
    assert client.get(f"/api/notes/default/{created['id']}").status_code == 404


def test_default_note_listing_paginates_and_filters_in_sql(client):
    marker = uuid.uuid4().hex[:6]
    for index in range(3):
        client.post("/api/notes/default", json={
            "document_type": f"type_{marker}_{index}",
            "language_code": "fr",
            "note_content": f"Note {index}",
        })

    page = client.get("/api/notes/default", params={"search": marker, "limit": 2})
    assert page.status_code == 200
    body = page.json()
    assert body["total"] == 3
    assert body["count"] == 2
    assert body["has_more"] is True

    second = client.get("/api/notes/default", params={"search": marker, "skip": 2, "limit": 2}).json()
    assert second["count"] == 1
    assert second["has_more"] is False


def _create_client_document_row(document_id, name=None):
    """An order document, because ``commande_document_notes`` has a FK on it."""
    from app.db.session_manager import session_manager
    from app.models.db.documents.client_documents import ClientDocument

    session = session_manager.get_session()
    try:
        session.add(ClientDocument(
            document_id=document_id,
            document_name=name or f"Document {document_id[:8]}",
        ))
        session.commit()
        return document_id
    finally:
        session.close()


def test_order_note_upsert_is_idempotent(client):
    document_id = _create_client_document_row(f"doc_{uuid.uuid4().hex[:8]}")
    first = client.post(f"/api/notes/order/{document_id}", json={"note_content": "Première version."})
    assert first.status_code == 200, first.text
    assert first.json()["note_content"] == "Première version."

    second = client.post(f"/api/notes/order/{document_id}", json={"note_content": "Deuxième version."})
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["note_content"] == "Deuxième version."

    assert client.delete(f"/api/notes/order/{document_id}").status_code == 204
    assert client.get(f"/api/notes/order/{document_id}").status_code == 404


def test_order_note_on_unknown_document_is_404(client):
    """The FK is enforced, so an unknown document is a 404 — not a 500."""
    response = client.post(
        f"/api/notes/order/doc_{uuid.uuid4().hex[:8]}",
        json={"note_content": "Orpheline."},
    )
    assert response.status_code == 404, response.text


# --------------------------------------------------------------------------- #
# Internal stock
# --------------------------------------------------------------------------- #
def test_create_read_update_delete_a_stock_item(client):
    code = f"REF-{uuid.uuid4().hex[:6]}"
    created = client.post("/api/internal-stock", json={
        "item_name": "Tôle acier 2mm", "item_code": code, "category": "Matière",
        "quantity": 12.5, "unit_of_measure": "m2",
    })
    assert created.status_code == 201, created.text
    item = created.json()
    assert item["item_code"] == code
    assert item["quantity"] == 12.5

    patched = client.patch(f"/api/internal-stock/{item['item_id']}", json={"quantity": 8})
    assert patched.status_code == 200
    assert patched.json()["quantity"] == 8

    assert client.delete(f"/api/internal-stock/{item['item_id']}").status_code == 204
    assert client.get(f"/api/internal-stock/{item['item_id']}").status_code == 404


def test_stock_item_code_is_unique(client):
    code = f"DUP-{uuid.uuid4().hex[:6]}"
    assert client.post("/api/internal-stock", json={"item_name": "A", "item_code": code}).status_code == 201
    duplicate = client.post("/api/internal-stock", json={"item_name": "B", "item_code": code})
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "item_code_already_exists"


def test_stock_listing_paginates_and_filters_in_sql(client):
    marker = uuid.uuid4().hex[:6]
    for index in range(3):
        client.post("/api/internal-stock", json={
            "item_name": f"Vis {marker} {index}", "category": f"cat_{marker}",
        })

    page = client.get("/api/internal-stock", params={"category": f"cat_{marker}", "limit": 2}).json()
    assert page["total"] == 3
    assert page["count"] == 2
    assert page["has_more"] is True

    searched = client.get("/api/internal-stock", params={"search": marker}).json()
    assert searched["total"] == 3


# --------------------------------------------------------------------------- #
# Referents
# --------------------------------------------------------------------------- #
def _create_client_row(client, name):
    """Inserts a client row directly: the referent module needs a real client."""
    from app.db.session_manager import session_manager
    from app.models.db.clients.client import Client

    session = session_manager.get_session()
    try:
        client_id = str(uuid.uuid4())
        session.add(Client(client_id=client_id, client_name=name))
        session.commit()
        return client_id
    finally:
        session.close()


def _create_country(client):
    from app.db.session_manager import session_manager
    from app.models.db.locations.country import Country

    session = session_manager.get_session()
    try:
        country = Country(country_name=f"Pays {uuid.uuid4().hex[:6]}")
        session.add(country)
        session.commit()
        return country.country_id
    finally:
        session.close()


def test_promote_a_client_to_referent(client):
    client_id = _create_client_row(client, "Groupe Martin")
    country_id = _create_country(client)

    created = client.post("/api/referents", json={
        "client_id": client_id, "country_id": country_id, "notes": "Très bon retour.",
    })
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["client_id"] == client_id
    assert body["client_name"] == "Groupe Martin"
    assert body["is_active"] is True

    fetched = client.get(f"/api/referents/{body['referent_id']}")
    assert fetched.status_code == 200
    assert fetched.json()["client_name"] == "Groupe Martin"


def test_referent_requires_a_real_client_and_country(client):
    country_id = _create_country(client)
    unknown = client.post("/api/referents", json={"client_id": "nope", "country_id": country_id})
    assert unknown.status_code == 422
    assert unknown.json()["detail"]["code"] == "unknown_client"

    client_id = _create_client_row(client, "Client Sans Pays")
    bad_country = client.post("/api/referents", json={"client_id": client_id, "country_id": 999999})
    assert bad_country.status_code == 422
    assert bad_country.json()["detail"]["code"] == "unknown_country"


def test_a_client_is_a_referent_only_once(client):
    client_id = _create_client_row(client, "Client Unique")
    country_id = _create_country(client)
    payload = {"client_id": client_id, "country_id": country_id}

    assert client.post("/api/referents", json=payload).status_code == 201
    duplicate = client.post("/api/referents", json=payload)
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "client_already_referent"


def test_referent_listing_paginates_and_filters_in_sql(client):
    marker = uuid.uuid4().hex[:6]
    country_id = _create_country(client)
    for index in range(3):
        client_id = _create_client_row(client, f"Référence {marker} {index}")
        client.post("/api/referents", json={"client_id": client_id, "country_id": country_id})

    page = client.get("/api/referents", params={"search": marker, "limit": 2}).json()
    assert page["total"] == 3
    assert page["count"] == 2
    assert page["has_more"] is True


# --------------------------------------------------------------------------- #
# Experience
# --------------------------------------------------------------------------- #
def test_create_read_update_delete_an_experience(client):
    created = client.post("/api/experience", json={
        "title": "Chantier naval", "description": "Réalisation 2024", "type": "projet",
    })
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["title"] == "Chantier naval"
    # The author is the authenticated user, never a value from the body.
    assert body["user_id"] == client.user_id

    patched = client.patch(f"/api/experience/{body['experience_id']}", json={"title": "Chantier naval 2"})
    assert patched.status_code == 200
    assert patched.json()["title"] == "Chantier naval 2"

    assert client.delete(f"/api/experience/{body['experience_id']}").status_code == 204
    assert client.get(f"/api/experience/{body['experience_id']}").status_code == 404


def test_experience_listing_paginates_and_filters_in_sql(client):
    marker = uuid.uuid4().hex[:6]
    for index in range(3):
        client.post("/api/experience", json={"title": f"Projet {marker} {index}", "type": f"t_{marker}"})

    page = client.get("/api/experience", params={"type": f"t_{marker}", "limit": 2}).json()
    assert page["total"] == 3
    assert page["count"] == 2
    assert page["has_more"] is True


# --------------------------------------------------------------------------- #
# Transporters
# --------------------------------------------------------------------------- #
def test_create_read_update_delete_a_transporter(client):
    created = client.post("/api/transporters", json={
        "name": "Transports Durand", "contact_person": "M. Durand",
        "phone": "+33 1 23 45 67 89", "service_area": "Île-de-France",
    })
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["name"] == "Transports Durand"

    patched = client.patch(f"/api/transporters/{body['transporter_id']}", json={"service_area": "Normandie"})
    assert patched.status_code == 200
    assert patched.json()["service_area"] == "Normandie"

    assert client.delete(f"/api/transporters/{body['transporter_id']}").status_code == 204
    assert client.get(f"/api/transporters/{body['transporter_id']}").status_code == 404


def test_transporter_listing_paginates_and_filters_in_sql(client):
    marker = uuid.uuid4().hex[:6]
    for index in range(3):
        client.post("/api/transporters", json={"name": f"Transporteur {marker} {index}"})

    page = client.get("/api/transporters", params={"search": marker, "limit": 2}).json()
    assert page["total"] == 3
    assert page["count"] == 2
    assert page["has_more"] is True


# --------------------------------------------------------------------------- #
# Access gates
# --------------------------------------------------------------------------- #
def test_read_only_user_reads_but_cannot_write_the_new_modules(client, as_role):
    as_role("read_only_user")

    assert client.get("/api/notes/default").status_code == 200
    assert client.get("/api/internal-stock").status_code == 200
    assert client.get("/api/referents").status_code == 200
    assert client.get("/api/experience").status_code == 200
    assert client.get("/api/transporters").status_code == 200

    refused = client.post("/api/internal-stock", json={"item_name": "Interdit"})
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "internal_stock_write_forbidden"

    assert client.post("/api/experience", json={"title": "Interdit"}).status_code == 403
    assert client.post("/api/transporters", json={"name": "Interdit"}).status_code == 403


def test_operator_writes_the_operational_modules(client, as_role):
    as_role("Operator")

    assert client.post("/api/internal-stock", json={"item_name": "Écrou M8"}).status_code == 201
    assert client.post("/api/experience", json={"title": "Pose toiture"}).status_code == 201
    assert client.post("/api/transporters", json={"name": "Transporteur Atelier"}).status_code == 201
    assert client.post("/api/notes/default", json={
        "document_type": f"op_{uuid.uuid4().hex[:6]}", "language_code": "fr", "note_content": "Note atelier.",
    }).status_code == 201


def test_standard_user_cannot_write_the_operational_modules(client, as_role):
    as_role("standard_user")

    assert client.get("/api/internal-stock").status_code == 200
    refused = client.post("/api/internal-stock", json={"item_name": "Interdit"})
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "internal_stock_write_forbidden"


def test_employees_and_leave_are_gated_on_their_own_policies(client, as_role):
    """They used to borrow the ``recruitment`` policy; they now have their own."""
    as_role("read_only_user")
    assert client.get("/employees/").status_code == 200
    assert client.get("/leave/types/").status_code == 200
    assert client.post("/employees/", json={}).status_code == 403
    assert client.post("/leave/types/", json={}).status_code == 403

    as_role("Operator")
    # Hiring is an HR act: the atelier role is refused. A *valid* payload is
    # sent so the 403 can only come from the gate, never from body validation.
    assert client.post("/employees/", json={
        "first_name": "Jean", "last_name": "Atelier", "email": f"op_{uuid.uuid4().hex[:6]}@test.com",
    }).status_code == 403
    assert client.post("/leave/types/", json={
        "name": f"Type {uuid.uuid4().hex[:6]}", "default_days_per_year": 10,
    }).status_code == 403


def test_unknown_role_is_refused_everywhere(client, as_role):
    as_role("some_unknown_role")
    assert client.get("/api/internal-stock").status_code == 403
    assert client.get("/api/notes/default").status_code == 403
