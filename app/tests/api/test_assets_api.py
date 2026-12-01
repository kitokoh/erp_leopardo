"""
HTTP tests for the assets module (``/assets``).

The previous version of this file called ``initialize_database()`` with no
argument — which now raises ``TypeError: initialize_database() missing 1
required positional argument: 'app_config'`` — and built its own schema with
PascalCase table names (``CompanyAssets``, ``AssetAssignments``,
``MediaItems``) that the migrations never create. Every test in the class died
at setup, before a single assertion ran.

These tests drive the real FastAPI app through ``TestClient`` against a real,
Alembic-migrated SQLite database, so they exercise routing, the access gates,
Pydantic validation and the schema together.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/api/test_assets_api.py -q
"""

import os
import subprocess
import sys
import uuid
from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    """A TestClient bound to a freshly migrated database and a seeded user."""
    db_path = str(tmp_path_factory.mktemp("assetsapi") / "test.db")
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
            user_id=str(uuid.uuid4()), username="assetsapi", email="assets@test.com",
            hashed_password=hash_password("x"), full_name="Assets API", is_active=True,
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
            username="assetsapi", email="assets@test.com", full_name="Assets API",
            role="Administrator", is_active=True, user_id=user_id,
        )

    def _override_get_db():
        db = session_manager.get_session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_current_active_user] = _override_user
    app.dependency_overrides[get_db_dependency] = _override_get_db

    # The cursor-based CRUDs open their own connection through the module-level
    # config; point it at the same migrated file.
    import app.db.connection as _connection
    _connection._db_config = {"database_type": "sqlite", "database_path": db_path}

    with TestClient(app) as test_client:
        test_client.db_path = db_path  # type: ignore[attr-defined]
        yield test_client

    app.dependency_overrides.clear()


def _asset_payload(**overrides) -> dict:
    payload = {
        "asset_name": "API Test Laptop",
        "asset_type": "Electronics",
        "serial_number": f"SN-API-{uuid.uuid4().hex[:8]}",
        "current_status": "In Stock",
        "purchase_date": date(2023, 1, 15).isoformat(),
        "purchase_value": 1200.50,
    }
    payload.update(overrides)
    return payload


def _create_asset(client, **overrides) -> dict:
    response = client.post("/assets/", json=_asset_payload(**overrides))
    assert response.status_code == 201, response.text
    return response.json()


# --------------------------------------------------------------------------- #
# Assets
# --------------------------------------------------------------------------- #
def test_create_asset_success(client):
    payload = _asset_payload()
    response = client.post("/assets/", json=payload)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["asset_name"] == payload["asset_name"]
    assert body["serial_number"] == payload["serial_number"]
    assert body["asset_id"]


def test_create_asset_missing_required_fields(client):
    response = client.post("/assets/", json={"asset_type": "Type", "current_status": "Status"})
    assert response.status_code == 422


def test_create_asset_duplicate_serial_number(client):
    serial = f"SN-DUP-{uuid.uuid4().hex[:8]}"
    first = client.post("/assets/", json=_asset_payload(serial_number=serial))
    assert first.status_code == 201, first.text

    second = client.post("/assets/", json=_asset_payload(serial_number=serial))
    assert second.status_code == 409, second.text


def test_get_assets_list(client):
    _create_asset(client)
    _create_asset(client)

    response = client.get("/assets/")
    assert response.status_code == 200, response.text
    body = response.json()
    assert isinstance(body["assets"], list)
    assert body["total"] >= 2
    assert body["count"] == len(body["assets"])


def test_get_asset_by_id_success(client):
    created = _create_asset(client)
    response = client.get(f"/assets/{created['asset_id']}")
    assert response.status_code == 200, response.text
    assert response.json()["asset_id"] == created["asset_id"]


def test_get_asset_by_id_not_found(client):
    response = client.get(f"/assets/{uuid.uuid4()}")
    assert response.status_code == 404, response.text


def test_update_asset_success(client):
    created = _create_asset(client)
    response = client.put(
        f"/assets/{created['asset_id']}",
        json={"asset_name": "Updated API Laptop", "current_status": "Maintenance"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["asset_name"] == "Updated API Laptop"
    assert body["current_status"] == "Maintenance"


def test_delete_asset_success(client):
    created = _create_asset(client)
    asset_id = created["asset_id"]

    response = client.delete(f"/assets/{asset_id}")
    assert response.status_code == 204, response.text

    assert client.get(f"/assets/{asset_id}").status_code == 404

    deleted = client.get(f"/assets/{asset_id}?include_deleted=true")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["is_deleted"]


# --------------------------------------------------------------------------- #
# Assignments
# --------------------------------------------------------------------------- #
def _create_personnel(client) -> int:
    """A ``company_personnel`` row, the parent of an assignment."""
    import sqlite3

    conn = sqlite3.connect(client.db_path)  # type: ignore[attr-defined]
    try:
        now = datetime.now(timezone.utc).isoformat()
        cursor = conn.execute(
            "INSERT INTO company_personnel (company_id, name, role, email, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            ("COMP-DB", f"DB Test User {uuid.uuid4().hex[:6]}", "Tester",
             f"db.user.{uuid.uuid4().hex[:6]}@example.com", now),
        )
        conn.commit()
        return cursor.lastrowid
    finally:
        conn.close()


def test_create_assignment_success(client):
    asset = _create_asset(client)
    personnel_id = _create_personnel(client)

    response = client.post(
        "/assets/assignments/",
        json={
            "asset_id": asset["asset_id"],
            "personnel_id": personnel_id,
            "assignment_date": datetime.now(timezone.utc).isoformat(),
            "assignment_status": "Assigned",
            "notes": "API Test Assignment",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["asset_id"] == asset["asset_id"]
    assert body["personnel_id"] == personnel_id
    assert body["notes"] == "API Test Assignment"
    assert body["assignment_id"]


# --------------------------------------------------------------------------- #
# Media links
# --------------------------------------------------------------------------- #
def _create_media_item(client) -> str:
    import sqlite3

    conn = sqlite3.connect(client.db_path)  # type: ignore[attr-defined]
    try:
        media_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "INSERT INTO media_items (media_item_id, title, item_type, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (media_id, "DB Media LinkTest", "image", now, now),
        )
        conn.commit()
        return media_id
    finally:
        conn.close()


def test_link_media_to_asset_success(client):
    asset = _create_asset(client)
    media_item_id = _create_media_item(client)

    response = client.post(
        f"/assets/assets/{asset['asset_id']}/media/link",
        json={"media_item_id": media_item_id, "alt_text": "API Test Link", "display_order": 1},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["media_item_id"] == media_item_id
    assert body["asset_id"] == asset["asset_id"]
    assert body["alt_text"] == "API Test Link"
    assert body["link_id"]
