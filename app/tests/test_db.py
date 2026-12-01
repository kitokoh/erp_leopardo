"""
Tests for the contact pagination and the client/transporter assignment.

The previous version of this file drove ``app.db`` as if it were a module of
free functions with a mutable ``DATABASE_NAME`` global::

    import app.db as db_manager
    db_manager.DATABASE_NAME = "test_pagination_db.sqlite"
    db_manager.add_client(...)

``app.db`` exports none of that — it only re-exports the connection helpers
(``get_db_connection``, ``initialize_engine_and_session``, ...). Every test in
the file therefore died at setup with
``AttributeError: module 'app.db' has no attribute 'DATABASE_NAME'``, and the
schema it expected (PascalCase ``ClientContacts`` / ``Contacts`` / ``Clients``)
does not exist in the migrations either.

These tests run against a real, migrated SQLite database (Alembic head) and
call the CRUD modules that actually own the functions. The CRUDs speak the
DB-API, so they get a raw ``sqlite3`` connection (``migrated_sqlite``), not a
SQLAlchemy ``Session``.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/test_db.py -q
"""

import uuid
from datetime import datetime, timezone

import pytest

from app.db.cruds.clients import client_transporters_crud
from app.db.cruds.misc import contacts_crud, transporters_crud
from app.tests.db.alembic_db import migrated_sqlite  # noqa: F401 - fixture


def _unique(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def _make_client(conn, name: str) -> str:
    """
    Inserts a client row directly.

    ``clients_crud.add_client`` needs a SQLAlchemy ``Session`` and a
    ``created_by_user_id``; these tests only need a valid parent row for the
    contact links, so a direct insert keeps the fixture small and explicit.
    """
    user_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "INSERT INTO users (user_id, username, email, hashed_password, full_name, is_active, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
        (user_id, f"dbtest_{user_id[:6]}", f"{user_id[:6]}@test.com", "x", "DB Test", now, now),
    )
    client_id = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO clients (client_id, client_name, project_identifier, created_by_user_id, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (client_id, name, _unique("PAG").upper(), user_id, now, now),
    )
    conn.commit()
    return client_id


# --------------------------------------------------------------------------- #
# Contact pagination
# --------------------------------------------------------------------------- #
@pytest.fixture()
def client_with_contacts(migrated_sqlite):
    """
    A client with 25 contacts, named ``Contact 00`` .. ``Contact 24``.

    ``get_contacts_for_client`` orders by ``c.name``, so the names are what the
    pagination assertions read.
    """
    conn = migrated_sqlite
    client_id = _make_client(conn, "Test Client For Pagination")

    for i in range(25):
        contact_id = contacts_crud.add_contact(
            {"name": f"Contact {i:02d}", "email": f"contact{i:02d}@example.com"}, conn=conn
        )
        assert contact_id is not None
        link_id = contacts_crud.link_contact_to_client(client_id, contact_id, conn=conn)
        assert link_id is not None

    return conn, client_id


def test_get_all_contacts_no_limit(client_with_contacts):
    conn, client_id = client_with_contacts
    contacts = contacts_crud.get_contacts_for_client(client_id, conn=conn)
    assert len(contacts) == 25
    assert [c["name"] for c in contacts] == [f"Contact {i:02d}" for i in range(25)]


def test_get_contacts_with_limit(client_with_contacts):
    conn, client_id = client_with_contacts
    contacts = contacts_crud.get_contacts_for_client(client_id, limit=10, conn=conn)
    assert len(contacts) == 10
    assert contacts[0]["name"] == "Contact 00"
    assert contacts[9]["name"] == "Contact 09"


def test_get_contacts_with_limit_and_offset(client_with_contacts):
    conn, client_id = client_with_contacts
    contacts = contacts_crud.get_contacts_for_client(client_id, limit=10, offset=5, conn=conn)
    assert len(contacts) == 10
    assert contacts[0]["name"] == "Contact 05"
    assert contacts[9]["name"] == "Contact 14"


def test_get_contacts_limit_greater_than_total(client_with_contacts):
    conn, client_id = client_with_contacts
    contacts = contacts_crud.get_contacts_for_client(client_id, limit=30, conn=conn)
    assert len(contacts) == 25


def test_get_contacts_offset_out_of_bounds(client_with_contacts):
    conn, client_id = client_with_contacts
    assert contacts_crud.get_contacts_for_client(client_id, limit=10, offset=25, conn=conn) == []
    assert contacts_crud.get_contacts_for_client(client_id, limit=10, offset=125, conn=conn) == []


def test_get_contacts_limit_zero(client_with_contacts):
    conn, client_id = client_with_contacts
    assert contacts_crud.get_contacts_for_client(client_id, limit=0, conn=conn) == []


# --------------------------------------------------------------------------- #
# Client / transporter assignment
# --------------------------------------------------------------------------- #
@pytest.fixture()
def client_and_transporter(migrated_sqlite, tmp_path):
    conn = migrated_sqlite
    # ``client_transporters_crud`` opens its own connection through
    # ``get_raw_sqlite_connection()``, which reads the module-level config.
    # Point it at the same migrated file the fixture uses.
    import app.db.connection as _connection
    _connection._db_config = {
        "database_type": "sqlite",
        "database_path": conn.execute("PRAGMA database_list").fetchone()[2],
    }
    client_id = _make_client(conn, "Test Client for Carrier Email")
    # ``client_transporters_crud`` opens its own connection to the same file.
    # An open write transaction on this one would make that second connection
    # fail with "database is locked", so this fixture runs in autocommit mode.
    conn.isolation_level = None
    transporter_id = transporters_crud.add_transporter(
        {"name": _unique("Test Transporter")}, conn=conn
    )
    assert transporter_id is not None
    return conn, client_id, transporter_id


def test_assign_transporter_default_email_status(client_and_transporter):
    """Assigning a transporter defaults ``email_status`` to ``Pending``."""
    conn, client_id, transporter_id = client_and_transporter

    assignment_id = client_transporters_crud.assign_transporter_to_client(
        client_id, transporter_id, "Details", 100.0
    )
    assert assignment_id is not None

    assigned = client_transporters_crud.get_assigned_transporters_for_client(client_id)
    assert len(assigned) == 1
    assert assigned[0]["email_status"] == "Pending"
    assert assigned[0]["client_transporter_id"] == assignment_id


def test_update_client_transporter_email_status(client_and_transporter):
    conn, client_id, transporter_id = client_and_transporter

    assignment_id = client_transporters_crud.assign_transporter_to_client(
        client_id, transporter_id, "Initial Details", 200.0
    )
    assert assignment_id is not None

    assert client_transporters_crud.update_client_transporter_email_status(assignment_id, "Sent")
    assigned = client_transporters_crud.get_assigned_transporters_for_client(client_id)
    assert assigned[0]["email_status"] == "Sent"

    assert client_transporters_crud.update_client_transporter_email_status(assignment_id, "Failed")
    assigned = client_transporters_crud.get_assigned_transporters_for_client(client_id)
    assert assigned[0]["email_status"] == "Failed"

    # A non-existent assignment must report failure, not raise.
    assert not client_transporters_crud.update_client_transporter_email_status(99999, "Sent")


def test_get_assigned_transporters_includes_email_status(client_and_transporter):
    conn, client_id, transporter_id = client_and_transporter

    assignment_id = client_transporters_crud.assign_transporter_to_client(
        client_id, transporter_id, "Details for get test", 300.0
    )
    assert assignment_id is not None

    assigned = client_transporters_crud.get_assigned_transporters_for_client(client_id)
    assert len(assigned) == 1
    assert "email_status" in assigned[0]
    assert assigned[0]["email_status"] == "Pending"

    client_transporters_crud.update_client_transporter_email_status(assignment_id, "CustomStatus")
    assigned = client_transporters_crud.get_assigned_transporters_for_client(client_id)
    assert assigned[0]["email_status"] == "CustomStatus"
