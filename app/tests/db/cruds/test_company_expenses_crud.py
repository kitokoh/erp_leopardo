"""
Tests for ``app/db/cruds/misc/company_expenses_crud.py``.

The previous version built its own schema by monkey-patching
``init_schema.config.DATABASE_PATH`` and ``connection.get_db_connection``, then
called ``initialize_database()`` with no argument — a signature that now requires
an ``app_config``. Every test errored at setup with
``TypeError: initialize_database() missing 1 required positional argument``.

These tests run against a real, migrated SQLite database (Alembic head) and pass
the connection explicitly to every CRUD call, which is the API these functions
actually expose (``conn: Optional[sqlite3.Connection] = None``).

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/db/cruds/test_company_expenses_crud.py -q
"""

import uuid

import pytest

from app.db.cruds.misc.company_expenses_crud import (
    add_company_facture,
    get_company_facture_by_id,
    update_company_facture,
    soft_delete_company_facture,
    get_all_company_factures,
    add_company_expense,
    get_company_expense_by_id,
    update_company_expense,
    soft_delete_company_expense,
    get_all_company_expenses,
    link_facture_to_expense,
    unlink_facture_from_expense,
)
from app.tests.db.alembic_db import migrated_sqlite  # noqa: F401 - fixture


@pytest.fixture()
def conn(migrated_sqlite):
    """
    A migrated connection plus the user row the expenses reference.

    ``company_expenses.created_by_user_id`` is a real foreign key to
    ``users.user_id`` and foreign keys are ON in this fixture, so the user must
    exist before an expense can point at it. The old tests inserted into a
    ``Users`` table with PascalCase columns that the migrations never create.
    """
    migrated_sqlite.execute(
        "INSERT INTO users (user_id, username, email, hashed_password, is_active) "
        "VALUES (?, ?, ?, ?, 1)",
        (
            f"expense-user-{uuid.uuid4().hex[:8]}",
            f"expuser_{uuid.uuid4().hex[:8]}",
            f"{uuid.uuid4().hex[:8]}@test.com",
            "x",
        ),
    )
    migrated_sqlite.commit()
    return migrated_sqlite


@pytest.fixture()
def user_id(conn):
    """The id of the single user ``conn`` seeded (a ``sqlite3.Connection``
    cannot carry attributes, so the id is read back instead of attached)."""
    return conn.execute("SELECT user_id FROM users LIMIT 1").fetchone()["user_id"]


# --------------------------------------------------------------------------- #
# Company factures
# --------------------------------------------------------------------------- #
def test_add_and_get_company_facture(conn):
    facture_id = add_company_facture(
        original_file_name="test_invoice.pdf",
        stored_file_path="/path/to/test_invoice.pdf",
        file_mime_type="application/pdf",
        extraction_status="pending_extraction",
        conn=conn,
    )
    assert facture_id is not None

    retrieved = get_company_facture_by_id(facture_id, conn=conn)
    assert retrieved is not None
    assert retrieved["original_file_name"] == "test_invoice.pdf"
    assert retrieved["extraction_status"] == "pending_extraction"


def test_update_company_facture(conn):
    facture_id = add_company_facture("update_me.pdf", "/path/updatable.pdf", conn=conn)
    assert facture_id is not None

    assert update_company_facture(
        facture_id=facture_id,
        original_file_name="updated_name.pdf",
        extraction_status="data_extracted",
        conn=conn,
    )

    retrieved = get_company_facture_by_id(facture_id, conn=conn)
    assert retrieved["original_file_name"] == "updated_name.pdf"
    assert retrieved["extraction_status"] == "data_extracted"


def test_soft_delete_company_facture(conn):
    facture_id = add_company_facture("to_delete.pdf", "/path/to_delete.pdf", conn=conn)
    assert facture_id is not None

    assert soft_delete_company_facture(facture_id, conn=conn)

    # The default getter filters on ``is_deleted = 0``.
    assert get_company_facture_by_id(facture_id, conn=conn) is None


def test_get_all_company_factures(conn):
    add_company_facture("facture1.pdf", "/path/f1.pdf", extraction_status="pending", conn=conn)
    add_company_facture("facture2.pdf", "/path/f2.pdf", extraction_status="done", conn=conn)

    assert len(get_all_company_factures(conn=conn)) == 2

    pending = get_all_company_factures(extraction_status="pending", conn=conn)
    assert len(pending) == 1
    assert pending[0]["original_file_name"] == "facture1.pdf"


# --------------------------------------------------------------------------- #
# Company expenses
# --------------------------------------------------------------------------- #
def test_add_and_get_company_expense(conn, user_id):
    expense_id = add_company_expense(
        expense_date="2023-11-01",
        amount=100.50,
        currency="USD",
        recipient_name="Test Vendor",
        description="Office supplies",
        created_by_user_id=user_id,
        conn=conn,
    )
    assert expense_id is not None

    retrieved = get_company_expense_by_id(expense_id, conn=conn)
    assert retrieved is not None
    assert retrieved["recipient_name"] == "Test Vendor"
    assert retrieved["amount"] == 100.50


def test_update_company_expense(conn):
    expense_id = add_company_expense("2023-11-01", 50.0, "EUR", "Old Supplier", conn=conn)
    assert expense_id is not None

    assert update_company_expense(
        expense_id=expense_id, recipient_name="New Supplier", amount=75.25, conn=conn
    )
    retrieved = get_company_expense_by_id(expense_id, conn=conn)
    assert retrieved["recipient_name"] == "New Supplier"
    assert retrieved["amount"] == 75.25


def test_soft_delete_company_expense(conn):
    expense_id = add_company_expense("2023-11-01", 20.0, "CAD", "Temp Service", conn=conn)
    assert expense_id is not None

    assert soft_delete_company_expense(expense_id, conn=conn)
    assert get_company_expense_by_id(expense_id, conn=conn) is None


def test_get_all_company_expenses_with_filters(conn):
    add_company_expense("2023-10-15", 100.0, "USD", "Vendor A", "Office Food", conn=conn)
    add_company_expense("2023-10-20", 200.0, "USD", "Vendor B", "Software License", conn=conn)
    add_company_expense("2023-11-05", 150.0, "EUR", "Vendor A", "Travel Costs", conn=conn)

    assert len(get_all_company_expenses(conn=conn)) == 3
    assert len(get_all_company_expenses(currency="USD", conn=conn)) == 2
    assert len(get_all_company_expenses(recipient_name="Vendor A", conn=conn)) == 2
    assert len(get_all_company_expenses(date_from="2023-10-01", date_to="2023-10-31", conn=conn)) == 2

    food = get_all_company_expenses(description_keywords="Food", conn=conn)
    assert len(food) == 1
    assert food[0]["recipient_name"] == "Vendor A"


# --------------------------------------------------------------------------- #
# Facture <-> expense link
# --------------------------------------------------------------------------- #
def test_link_and_unlink_facture_to_expense(conn):
    facture_id = add_company_facture("linkable.pdf", "/path/linkable.pdf", conn=conn)
    assert facture_id is not None
    expense_id = add_company_expense("2023-11-01", 300.0, "USD", "Service Co", conn=conn)
    assert expense_id is not None

    assert link_facture_to_expense(expense_id, facture_id, conn=conn)
    assert get_company_expense_by_id(expense_id, conn=conn)["facture_id"] == facture_id

    assert unlink_facture_from_expense(expense_id, conn=conn)
    assert get_company_expense_by_id(expense_id, conn=conn)["facture_id"] is None


def test_update_expense_clear_facture_id(conn):
    facture_id = add_company_facture("clearable_link.pdf", "/path/clearable.pdf", conn=conn)
    assert facture_id is not None
    expense_id = add_company_expense(
        "2023-11-02", 400.0, "GBP", "Consultant", facture_id=facture_id, conn=conn
    )
    assert expense_id is not None
    assert get_company_expense_by_id(expense_id, conn=conn)["facture_id"] == facture_id

    # ``None`` clears the link.
    assert update_company_expense(expense_id=expense_id, facture_id=None, conn=conn)
    assert get_company_expense_by_id(expense_id, conn=conn)["facture_id"] is None

    # ``0`` is treated as "no facture" by the CRUD.
    link_facture_to_expense(expense_id, facture_id, conn=conn)
    assert update_company_expense(expense_id=expense_id, facture_id=0, conn=conn)
    assert get_company_expense_by_id(expense_id, conn=conn)["facture_id"] is None
