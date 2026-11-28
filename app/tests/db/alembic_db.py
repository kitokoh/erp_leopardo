"""
Shared fixtures for the legacy CRUD tests.

Why this module exists
----------------------
The legacy CRUD tests each built their own schema by hand — and every one of
them built a schema that does not exist in production: PascalCase table names
(``InternalStockItems``, ``DefaultDocumentNotes``), columns the migrations never
create (``manufacturer``, ``current_stock_level``, ``is_deleted``), and
``initialize_database()`` calls whose signature has changed. They therefore
passed against a fiction, or failed to even set up.

These fixtures give every test the **real** schema: a throwaway SQLite file
migrated with ``alembic upgrade head``, plus a raw ``sqlite3`` connection to it
(the cursor-based CRUDs speak the DB-API, not SQLAlchemy).

Usage
-----
    from app.tests.db.alembic_db import migrated_sqlite  # noqa: F401

    def test_something(migrated_sqlite):
        conn = migrated_sqlite
        ...
"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


def migrate(db_path: str) -> None:
    """Runs ``alembic upgrade head`` into ``db_path``."""
    env = os.environ.copy()
    env["ALEMBIC_DATABASE_URL"] = f"sqlite:///{db_path}"
    env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=PROJECT_ROOT, env=env, check=True, capture_output=True,
    )


@pytest.fixture()
def migrated_sqlite(tmp_path):
    """
    A raw ``sqlite3`` connection to a freshly migrated database.

    Foreign keys are ON, as in production, so a test that inserts a row with a
    dangling reference fails here instead of silently passing.
    """
    import sqlite3

    db_path = str(tmp_path / "test.db")
    migrate(db_path)

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture()
def migrated_session(tmp_path):
    """
    A SQLAlchemy ``Session`` on a freshly migrated database.

    For the CRUDs that take a ``Session`` (``roles_crud.add_role``,
    ``get_role_by_name``) rather than a raw connection.
    """
    db_path = str(tmp_path / "test.db")
    migrate(db_path)

    from app.db.session_manager import session_manager

    session_manager.engine = None
    session_manager.SessionLocal = None
    session_manager.initialize_engine_and_session(db_path)

    session = session_manager.get_session()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def migrated_db_path(tmp_path):
    """The path of a freshly migrated database, for tests that need both APIs."""
    db_path = str(tmp_path / "test.db")
    migrate(db_path)
    return db_path
