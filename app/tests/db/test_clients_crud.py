"""
Tests for app/db/cruds/clients/clients_crud.py.

These tests were previously written against an API that no longer exists: they
called `clients_crud.add_client(data, conn=session)` and expected a
`{'success': ..., 'client_id': ...}` dict, while the real signature is
`add_client(db, data)` (session first, no `conn` keyword). They also imported
`Base` from `db.session_manager`, a module path that does not exist, which
created a SECOND declarative Base and made `Base.metadata.create_all()` build
no tables at all ("no such table: users").

They now run against a real, migrated SQLite database (Alembic head) and the
real CRUD signatures.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/db/test_clients_crud.py -q
"""

import os
import subprocess
import sys
import uuid
from datetime import datetime, timedelta

import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    """Migrated SQLite database + initialised session manager."""
    db_path = str(tmp_path_factory.mktemp("clientscrud") / "test.db")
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

    session = session_manager.get_session()
    yield session
    session.close()


@pytest.fixture(scope="module")
def user_id(db):
    """A user to satisfy clients.created_by_user_id (FK to users)."""
    from app.models.db.users.user import User
    from app.utils.auth import hash_password

    uid = str(uuid.uuid4())
    db.add(User(
        user_id=uid, username=f"clienttest_{uid[:6]}", email=f"{uid[:6]}@test.com",
        hashed_password=hash_password("x"), full_name="Client Test", is_active=True,
    ))
    db.commit()
    return uid


@pytest.fixture()
def count_db(tmp_path_factory):
    """
    A dedicated, migrated database for the counting tests.

    The counting helpers run `SELECT COUNT(...) FROM clients` over the WHOLE
    table, so they cannot share a database with the CRUD tests above (which
    create clients of their own) nor with each other. Function scope gives each
    counting test a clean schema.
    """
    db_path = str(tmp_path_factory.mktemp("clientscount") / "test.db")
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

    session = session_manager.get_session()
    yield session
    session.close()


@pytest.fixture()
def count_user_id(count_db):
    from app.models.db.users.user import User
    from app.utils.auth import hash_password

    uid = str(uuid.uuid4())
    count_db.add(User(
        user_id=uid, username=f"counttest_{uid[:6]}", email=f"{uid[:6]}@test.com",
        hashed_password=hash_password("x"), full_name="Count Test", is_active=True,
    ))
    count_db.commit()
    return uid


@pytest.fixture()
def crud():
    from app.db.cruds.clients.clients_crud import ClientsCRUD
    return ClientsCRUD()


def _client_data(user_id, name="Test Client"):
    return {
        "client_name": name,
        "created_by_user_id": user_id,
        "price": 100.50,
        "company_name": "Test Company A",
        "category": "Test Category",
    }


def test_add_client_success(db, user_id, crud):
    result = crud.add_client(db, _client_data(user_id, "Add Success"))
    assert result["success"], result
    client_id = result["client_id"]

    from app.models.db.clients.client import Client
    row = db.query(Client).filter_by(client_id=client_id).first()
    assert row is not None
    assert row.client_name == "Add Success"
    assert row.is_deleted in (0, False)


def test_add_client_missing_required_field(db, user_id, crud):
    data = _client_data(user_id)
    del data["client_name"]

    result = crud.add_client(db, data)
    assert result["success"] is False
    assert "Missing required field: client_name" in result["error"]


def test_add_client_invalid_price_type(db, user_id, crud):
    data = _client_data(user_id)
    data["price"] = "not_a_number"

    result = crud.add_client(db, data)
    assert result["success"] is False
    assert "Invalid data type for price" in result["error"]


def test_get_client_by_id_exists(db, user_id, crud):
    client_id = crud.add_client(db, _client_data(user_id, "Get By Id"))["client_id"]

    client = crud.get_client_by_id(db, client_id)
    assert client is not None
    assert client.client_name == "Get By Id"


def test_get_client_by_id_not_exists(db, crud):
    assert crud.get_client_by_id(db, "non_existent_id") is None


def test_soft_delete_client(db, user_id, crud):
    client_id = crud.add_client(db, _client_data(user_id, "Soft Delete"))["client_id"]

    assert crud.delete_client(db, client_id)["success"] is True

    from app.models.db.clients.client import Client
    row = db.query(Client).filter_by(client_id=client_id).first()
    assert row.is_deleted in (1, True)
    assert row.deleted_at is not None

    # Excluded by default, included on demand
    assert crud.get_client_by_id(db, client_id) is None
    assert crud.get_client_by_id(db, client_id, include_deleted=True) is not None


def test_delete_non_existent_client(db, crud):
    result = crud.delete_client(db, "non_existent_id")
    assert result["success"] is False
    assert "not found or already deleted" in result["error"]


def test_get_all_clients_and_pagination(db, user_id, crud):
    a = crud.add_client(db, _client_data(user_id, "List A"))["client_id"]
    b = crud.add_client(db, _client_data(user_id, "List B"))["client_id"]

    all_clients = crud.get_all_clients(db)
    ids = [c["client_id"] for c in all_clients]
    assert a in ids and b in ids

    paginated = crud.get_all_clients(db, limit=1, offset=0)
    assert len(paginated) == 1

    # Soft-deleted clients are excluded unless asked for
    crud.delete_client(db, a)
    active_ids = [c["client_id"] for c in crud.get_all_clients(db)]
    assert a not in active_ids
    assert b in active_ids

    with_deleted = [c["client_id"] for c in crud.get_all_clients(db, include_deleted=True)]
    assert a in with_deleted


def test_update_client_success(db, user_id, crud):
    client_id = crud.add_client(db, _client_data(user_id, "Before Update"))["client_id"]

    result = crud.update_client(db, client_id, {"client_name": "Updated Name", "price": 150.00})
    assert result["success"] is True
    assert result["updated_count"] == 1

    updated = crud.get_client_by_id(db, client_id)
    assert updated.client_name == "Updated Name"
    assert updated.price == 150.00


def test_update_client_non_existent(db, crud):
    result = crud.update_client(db, "non_existent_id", {"client_name": "New Name"})
    assert result["success"] is True
    assert result["updated_count"] == 0


def test_update_client_invalid_data_type(db, user_id, crud):
    client_id = crud.add_client(db, _client_data(user_id, "Bad Price"))["client_id"]

    result = crud.update_client(db, client_id, {"price": "not_a_valid_price"})
    assert result["success"] is False
    assert "Invalid data type for price" in result["error"]


def test_add_and_get_client_notes(db, user_id, crud):
    client_id = crud.add_client(db, _client_data(user_id, "Notes Client"))["client_id"]

    note_text = "This is a test note."
    added = crud.add_client_note(db, client_id, note_text, user_id)
    assert added["success"] is True
    assert added["note_id"] is not None

    notes = crud.get_client_notes(db, client_id)
    assert len(notes) == 1
    assert notes[0]["note_text"] == note_text
    assert notes[0]["user_id"] == user_id


def test_get_client_notes_no_notes(db, user_id, crud):
    client_id = crud.add_client(db, _client_data(user_id, "No Notes"))["client_id"]
    assert crud.get_client_notes(db, client_id) == []


# --------------------------------------------------------------------------- #
# Reporting / counting helpers
# --------------------------------------------------------------------------- #
def _insert_client(db, user_id, name, created_at, is_deleted=False, deleted_at=None, status_id=None):
    from app.models.db.clients.client import Client

    cid = str(uuid.uuid4())
    db.add(Client(
        client_id=cid, client_name=name, created_by_user_id=user_id,
        created_at=created_at, updated_at=created_at,
        is_deleted=is_deleted, deleted_at=deleted_at, status_id=status_id,
    ))
    db.commit()
    return cid


def _iso(dt):
    return dt.isoformat() + "Z"


def test_get_clients_count_created_between(count_db, count_user_id, crud):
    base = datetime(2023, 2, 10, 12, 0, 0)
    _insert_client(count_db, count_user_id, "Between Active", base)
    _insert_client(count_db, count_user_id, "Between Deleted", base, is_deleted=True, deleted_at=base)

    start, end = _iso(datetime(2023, 2, 1)), _iso(datetime(2023, 2, 28, 23, 59, 59))

    assert crud.get_clients_count_created_between(count_db, start, end, include_deleted=False) == 1
    assert crud.get_clients_count_created_between(count_db, start, end, include_deleted=True) == 2


def test_get_clients_count_created_between_no_match(count_db, crud):
    start, end = _iso(datetime(2023, 4, 1)), _iso(datetime(2023, 4, 30, 23, 59, 59))
    assert crud.get_clients_count_created_between(count_db, start, end) == 0


def test_get_total_clients_count_up_to_date(count_db, count_user_id, crud):
    target = datetime(2023, 3, 20, 10, 0, 0)
    _insert_client(count_db, count_user_id, "UpTo Active", datetime(2023, 1, 10, 10, 0, 0))
    _insert_client(count_db, count_user_id, "UpTo Later", datetime(2023, 3, 21, 0, 0, 0))
    # Deleted AFTER the target date -> still counted at the target date
    _insert_client(count_db, count_user_id, "UpTo Deleted Later", datetime(2023, 1, 10, 10, 0, 0),
                   is_deleted=True, deleted_at=datetime(2023, 3, 25, 0, 0, 0))
    # Deleted BEFORE the target date -> not counted
    _insert_client(count_db, count_user_id, "UpTo Deleted Before", datetime(2023, 1, 10, 10, 0, 0),
                   is_deleted=True, deleted_at=datetime(2023, 1, 15, 0, 0, 0))

    count = crud.get_total_clients_count_up_to_date(count_db, _iso(target))
    assert count == 2


def test_get_active_clients_count_up_to_date_excludes_archived(count_db, count_user_id, crud):
    from app.models.db.settings.status_setting import StatusSetting

    active = StatusSetting(status_name="Active", status_type="Client", is_archival_status=False)
    archived = StatusSetting(status_name="Archived", status_type="Client", is_archival_status=True)
    count_db.add_all([active, archived])
    count_db.commit()

    target = datetime(2023, 3, 15, 0, 0, 0)
    _insert_client(count_db, count_user_id, "Active 1", datetime(2023, 1, 1), status_id=active.status_id)
    _insert_client(count_db, count_user_id, "Active 2", datetime(2023, 1, 5))
    _insert_client(count_db, count_user_id, "Archived 1", datetime(2023, 1, 10), status_id=archived.status_id)
    _insert_client(count_db, count_user_id, "Active Later", datetime(2023, 4, 1), status_id=active.status_id)

    count = crud.get_active_clients_count_up_to_date(count_db, _iso(target))
    assert count == 2
