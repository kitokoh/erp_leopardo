"""
HTTP integration tests for the invoices (payments) module.

The previous version could not even be collected: it imported ``api.main``,
``core.config`` and ``app.db.init_schema`` — three paths that do not exist in
this layout — and it built its schema with ``initialize_database()`` on an
in-memory database, so it never touched the real one.

These tests drive the real FastAPI app through ``TestClient`` against a real,
Alembic-migrated SQLite database, with the real request/response models.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/api/test_payments_api.py -q
"""

import os
import subprocess
import sys
import uuid
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))

_CURRENT_ROLE = {"value": "Administrator"}


@pytest.fixture()
def as_role():
    previous = _CURRENT_ROLE["value"]

    def _set(role: str) -> None:
        _CURRENT_ROLE["value"] = role

    yield _set
    _CURRENT_ROLE["value"] = previous


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    db_path = str(tmp_path_factory.mktemp("payments") / "test.db")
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

    from app.models.db.users.user import User
    from app.utils.auth import hash_password

    session = session_manager.get_session()
    try:
        user = User(
            user_id=str(uuid.uuid4()), username="payments", email="payments@test.com",
            hashed_password=hash_password("x"), full_name="Payments", is_active=True,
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
            username="payments", email="payments@test.com", full_name="Payments",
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

    # ``invoices_crud`` does ``from app.core.config import DATABASE_PATH``, so it
    # holds its own copy of the path. Without this patch it opens the default
    # database file instead of the migrated test one, and every insert fails on
    # a foreign key because the client row lives in the other file.
    from app.db.cruds.invoices import invoices_crud as _invoices_crud
    _invoices_crud.DATABASE_PATH = db_path

    with TestClient(app) as test_client:
        test_client.user_id = user_id  # type: ignore[attr-defined]
        yield test_client

    app.dependency_overrides.clear()


def _create_client_row(name=None):
    from app.db.session_manager import session_manager
    from app.models.db.clients.client import Client

    session = session_manager.get_session()
    try:
        client_id = str(uuid.uuid4())
        session.add(Client(client_id=client_id, client_name=name or f"Client {client_id[:8]}"))
        session.commit()
        return client_id
    finally:
        session.close()


def _create_project_row(client_id, name=None):
    """A project, because ``invoices.project_id`` is a foreign key."""
    from app.db.session_manager import session_manager
    from app.models.db.projects.project import Project

    session = session_manager.get_session()
    try:
        project_id = str(uuid.uuid4())
        session.add(Project(
            project_id=project_id, client_id=client_id,
            project_name=name or f"Projet {project_id[:8]}",
        ))
        session.commit()
        return project_id
    finally:
        session.close()


def _invoice_payload(client_id, **overrides):
    today = date.today()
    payload = {
        "client_id": client_id,
        "invoice_number": f"INV-{uuid.uuid4().hex[:8].upper()}",
        "issue_date": today.isoformat(),
        "due_date": (today + timedelta(days=30)).isoformat(),
        "total_amount": 1200.0,
        "currency": "EUR",
        "payment_status": "unpaid",
    }
    payload.update(overrides)
    return payload


def test_create_and_get_invoice(client):
    client_id = _create_client_row()
    created = client.post("/api/v1/payments/invoices/", json=_invoice_payload(client_id))
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["invoice_id"]
    assert body["total_amount"] == 1200.0
    assert body["payment_status"] == "unpaid"

    fetched = client.get(f"/api/v1/payments/invoices/{body['invoice_id']}")
    assert fetched.status_code == 200
    assert fetched.json()["invoice_number"] == body["invoice_number"]


def test_create_invoice_invalid_data(client):
    """A missing required field is a 422, not a 500."""
    assert client.post("/api/v1/payments/invoices/", json={"client_id": "x"}).status_code == 422


def test_create_invoice_requires_a_real_client(client):
    """
    ``invoices.client_id`` is a foreign key: an invoice for a client that does
    not exist must be refused, not stored.
    """
    response = client.post("/api/v1/payments/invoices/", json=_invoice_payload(str(uuid.uuid4())))
    assert response.status_code == 500
    assert "Failed to create invoice" in response.json()["detail"]


def test_get_invoice_not_found(client):
    assert client.get(f"/api/v1/payments/invoices/{uuid.uuid4()}").status_code == 404


def test_update_invoice(client):
    client_id = _create_client_row()
    created = client.post("/api/v1/payments/invoices/", json=_invoice_payload(client_id)).json()

    updated = client.put(f"/api/v1/payments/invoices/{created['invoice_id']}", json={
        "payment_status": "paid",
        "payment_date": date.today().isoformat(),
        "payment_method": "transfer",
    })
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["payment_status"] == "paid"
    assert body["payment_method"] == "transfer"


def test_update_invoice_not_found(client):
    assert client.put(f"/api/v1/payments/invoices/{uuid.uuid4()}", json={"payment_status": "paid"}).status_code == 404


def test_delete_invoice(client):
    client_id = _create_client_row()
    created = client.post("/api/v1/payments/invoices/", json=_invoice_payload(client_id)).json()

    assert client.delete(f"/api/v1/payments/invoices/{created['invoice_id']}").status_code == 204
    assert client.get(f"/api/v1/payments/invoices/{created['invoice_id']}").status_code == 404


def test_delete_invoice_not_found(client):
    assert client.delete(f"/api/v1/payments/invoices/{uuid.uuid4()}").status_code == 404


def test_list_invoices_paginates_in_sql(client):
    client_id = _create_client_row()
    for _ in range(3):
        assert client.post("/api/v1/payments/invoices/", json=_invoice_payload(client_id)).status_code == 201

    page = client.get("/api/v1/payments/invoices/", params={"client_id": client_id, "limit": 2})
    assert page.status_code == 200
    body = page.json()
    assert body["total"] == 3
    assert body["count"] == 2
    assert body["has_more"] is True

    second = client.get("/api/v1/payments/invoices/", params={"client_id": client_id, "offset": 2, "limit": 2}).json()
    assert second["count"] == 1
    assert second["has_more"] is False


def test_list_invoices_filters_by_payment_status(client):
    client_id = _create_client_row()
    paid = client.post("/api/v1/payments/invoices/", json=_invoice_payload(client_id, payment_status="paid")).json()
    client.post("/api/v1/payments/invoices/", json=_invoice_payload(client_id, payment_status="unpaid"))

    page = client.get("/api/v1/payments/invoices/", params={"client_id": client_id, "payment_status": "paid"}).json()
    assert page["total"] == 1
    assert page["invoices"][0]["invoice_id"] == paid["invoice_id"]


def test_list_invoices_by_client_id_endpoint(client):
    client_id = _create_client_row()
    created = client.post("/api/v1/payments/invoices/", json=_invoice_payload(client_id)).json()

    response = client.get(f"/api/v1/payments/invoices/client/{client_id}")
    assert response.status_code == 200
    ids = {row["invoice_id"] for row in response.json()}
    assert created["invoice_id"] in ids


def test_list_invoices_by_project_id_endpoint(client):
    client_id = _create_client_row()
    project_id = _create_project_row(client_id)
    created = client.post("/api/v1/payments/invoices/", json=_invoice_payload(client_id, project_id=project_id)).json()

    response = client.get(f"/api/v1/payments/invoices/project/{project_id}")
    assert response.status_code == 200
    ids = {row["invoice_id"] for row in response.json()}
    assert created["invoice_id"] in ids


def test_read_only_user_reads_but_cannot_write_invoices(client, as_role):
    client_id = _create_client_row()
    created = client.post("/api/v1/payments/invoices/", json=_invoice_payload(client_id)).json()

    as_role("read_only_user")
    assert client.get(f"/api/v1/payments/invoices/{created['invoice_id']}").status_code == 200
    refused = client.post("/api/v1/payments/invoices/", json=_invoice_payload(client_id))
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "invoices_write_forbidden"


def test_operator_cannot_write_invoices(client, as_role):
    """Invoices are accounting documents: the atelier role is refused."""
    client_id = _create_client_row()
    as_role("Operator")
    refused = client.post("/api/v1/payments/invoices/", json=_invoice_payload(client_id))
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "invoices_write_forbidden"
