"""
Tests for ``app/db/cruds/misc/referents_crud.py``.

The previous version built its own schema with PascalCase table names and
columns the migrations never create, then called ``initialize_database()`` with
no argument. It could not run against the real database.

These tests run against a real, migrated SQLite database (Alembic head), with
foreign keys ON — so a referent pointing at a client or a country that does not
exist is refused here, exactly as in production.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/db/cruds/test_referents_crud.py -q
"""

import uuid

from app.db.cruds.misc import referents_crud
from app.tests.db.alembic_db import migrated_sqlite  # noqa: F401 - fixture

crud = referents_crud.ReferentsCRUD()


def _create_client(conn, name=None):
    client_id = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO clients (client_id, client_name, created_at) VALUES (?, ?, datetime('now'))",
        (client_id, name or f"Client {client_id[:8]}"),
    )
    conn.commit()
    return client_id


def _create_country(conn, name=None):
    cursor = conn.execute(
        "INSERT INTO countries (country_name, created_at) VALUES (?, datetime('now'))",
        (name or f"Pays {uuid.uuid4().hex[:6]}",),
    )
    conn.commit()
    return cursor.lastrowid


def _create_user(conn):
    user_id = str(uuid.uuid4())
    conn.execute(
        """
        INSERT INTO users (user_id, username, email, hashed_password, is_active, created_at)
        VALUES (?, ?, ?, ?, 1, datetime('now'))
        """,
        (user_id, f"u_{user_id[:8]}", f"{user_id[:8]}@test.com", "x"),
    )
    conn.commit()
    return user_id


def test_add_referent(migrated_sqlite):
    conn = migrated_sqlite
    client_id = _create_client(conn, "Groupe Martin")
    country_id = _create_country(conn)
    user_id = _create_user(conn)

    referent_id = crud.add_referent(
        client_id, country_id, None, None, "Très bon retour.", user_id, conn=conn
    )
    assert referent_id is not None

    referent = crud.get_referent_by_id(referent_id, conn=conn)
    assert referent is not None
    assert referent["client_id"] == client_id
    assert referent["country_id"] == country_id
    assert referent["notes"] == "Très bon retour."
    assert referent["is_active"] in (1, True)


def test_add_duplicate_referent_for_same_client(migrated_sqlite):
    conn = migrated_sqlite
    client_id = _create_client(conn)
    country_id = _create_country(conn)
    user_id = _create_user(conn)

    assert crud.add_referent(client_id, country_id, None, None, None, user_id, conn=conn) is not None
    # ``referents.client_id`` is UNIQUE: a client is a referent once.
    assert crud.add_referent(client_id, country_id, None, None, None, user_id, conn=conn) is None


def test_add_referent_requires_a_real_client(migrated_sqlite):
    """The foreign key is enforced: a dangling client_id is refused."""
    conn = migrated_sqlite
    country_id = _create_country(conn)
    user_id = _create_user(conn)

    assert crud.add_referent(str(uuid.uuid4()), country_id, None, None, None, user_id, conn=conn) is None


def test_get_referent_by_client_id(migrated_sqlite):
    conn = migrated_sqlite
    client_id = _create_client(conn)
    country_id = _create_country(conn)
    user_id = _create_user(conn)

    referent_id = crud.add_referent(client_id, country_id, None, None, None, user_id, conn=conn)
    referent = crud.get_referent_by_client_id(client_id, conn=conn)
    assert referent is not None
    assert referent["referent_id"] == referent_id


def test_get_all_referents(migrated_sqlite):
    conn = migrated_sqlite
    country_id = _create_country(conn)
    user_id = _create_user(conn)
    first = _create_client(conn, "Alpha Référence")
    second = _create_client(conn, "Beta Référence")

    crud.add_referent(first, country_id, None, None, None, user_id, conn=conn)
    crud.add_referent(second, country_id, None, None, None, user_id, conn=conn)

    referents = crud.get_all_referents(conn=conn)
    names = {row["client_name"] for row in referents}
    assert "Alpha Référence" in names
    assert "Beta Référence" in names


def test_update_referent(migrated_sqlite):
    conn = migrated_sqlite
    client_id = _create_client(conn)
    country_id = _create_country(conn)
    user_id = _create_user(conn)

    referent_id = crud.add_referent(client_id, country_id, None, None, "Avant.", user_id, conn=conn)
    assert crud.update_referent(referent_id, {"notes": "Après."}, conn=conn) is True

    referent = crud.get_referent_by_id(referent_id, conn=conn)
    assert referent["notes"] == "Après."


def test_set_referent_active_status(migrated_sqlite):
    conn = migrated_sqlite
    client_id = _create_client(conn)
    country_id = _create_country(conn)
    user_id = _create_user(conn)

    referent_id = crud.add_referent(client_id, country_id, None, None, None, user_id, conn=conn)
    assert crud.set_referent_active_status(referent_id, False, conn=conn) is True

    referent = crud.get_referent_by_id(referent_id, conn=conn)
    assert referent["is_active"] in (0, False)

    # An inactive referent is hidden from the default lookup.
    assert crud.get_referent_by_client_id(client_id, conn=conn) is None
    assert crud.get_referent_by_client_id(client_id, conn=conn, include_inactive=True) is not None


def test_get_all_referents_filters(migrated_sqlite):
    conn = migrated_sqlite
    country_a = _create_country(conn, "Pays A")
    country_b = _create_country(conn, "Pays B")
    user_id = _create_user(conn)
    client_a = _create_client(conn, "Filtre Alpha")
    client_b = _create_client(conn, "Filtre Beta")

    crud.add_referent(client_a, country_a, None, None, None, user_id, conn=conn)
    crud.add_referent(client_b, country_b, None, None, None, user_id, conn=conn)

    by_country = crud.get_all_referents(filters={"country_id": country_a}, conn=conn)
    assert len(by_country) == 1
    assert by_country[0]["client_id"] == client_a

    by_name = crud.get_all_referents(filters={"client_name": "Filtre Beta"}, conn=conn)
    assert len(by_name) == 1
    assert by_name[0]["client_id"] == client_b


def test_get_all_referents_paginates_in_sql(migrated_sqlite):
    conn = migrated_sqlite
    country_id = _create_country(conn)
    user_id = _create_user(conn)
    for index in range(3):
        crud.add_referent(
            _create_client(conn, f"Page {index}"), country_id, None, None, None, user_id, conn=conn
        )

    page = crud.get_all_referents(limit=2, offset=0, conn=conn)
    assert len(page) == 2

    second = crud.get_all_referents(limit=2, offset=2, conn=conn)
    assert len(second) == 1


def test_delete_referent(migrated_sqlite):
    conn = migrated_sqlite
    client_id = _create_client(conn)
    country_id = _create_country(conn)
    user_id = _create_user(conn)

    referent_id = crud.add_referent(client_id, country_id, None, None, None, user_id, conn=conn)
    assert crud.delete_referent(referent_id, conn=conn) is True
    assert crud.get_referent_by_id(referent_id, conn=conn) is None
