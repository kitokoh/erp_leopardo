"""
Tests for app/db/cruds/invoices/invoices_crud.py.

The previous version of this file could not run at all:

* it imported ``from app.db import init_schema`` and ``from core import config``,
  two modules that do not exist in this project, so collection failed;
* it created its own ``Clients`` / ``Projects`` / ``StatusSettings`` / ``Users``
  tables with PascalCase names, while the real schema (Alembic head) uses
  snake_case names;
* it inserted into ``Users (user_id, username, password_hash, email, role)``,
  while the real ``users`` table has ``hashed_password`` and ``role_id``.

The tests now run against a real, migrated SQLite database and the real
signatures, so they exercise the same schema the application uses.

``invoices_crud`` reads ``DATABASE_PATH`` from its own module namespace (it does
``from app.core.config import DATABASE_PATH``), so the fixture patches that
attribute rather than the config module.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/db/test_invoices_crud.py -q
"""

import os
import subprocess
import sys
import uuid
from datetime import date, timedelta

import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


@pytest.fixture(scope="module")
def db_path(tmp_path_factory):
    """Path to a freshly migrated database."""
    path = str(tmp_path_factory.mktemp("invoices") / "test.db")
    env = os.environ.copy()
    env["ALEMBIC_DATABASE_URL"] = f"sqlite:///{path}"
    env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=PROJECT_ROOT, env=env, check=True, capture_output=True,
    )
    return path


@pytest.fixture()
def crud(db_path, monkeypatch):
    """The invoices CRUD, pointed at the migrated test database."""
    from app.db.cruds.invoices import invoices_crud
    monkeypatch.setattr(invoices_crud, "DATABASE_PATH", db_path)
    return invoices_crud


@pytest.fixture()
def sql(db_path):
    """Raw SQL helper for seeding the rows an invoice depends on."""
    import sqlite3

    def _execute(statement, params=()):
        connection = sqlite3.connect(db_path)
        connection.row_factory = sqlite3.Row
        try:
            cursor = connection.cursor()
            cursor.execute(statement, params)
            connection.commit()
            return cursor.lastrowid
        finally:
            connection.close()

    return _execute


@pytest.fixture()
def client_id(sql):
    """A client, because invoices.client_id is NOT NULL with a foreign key."""
    value = str(uuid.uuid4())
    sql(
        "INSERT INTO clients (client_id, client_name, project_identifier, "
        "default_base_folder_path) VALUES (?, ?, ?, ?)",
        (value, "Test Client", "TC1", f"/tmp/{value}"),
    )
    return value


@pytest.fixture()
def project_id(sql, client_id):
    """A project belonging to the client above."""
    value = str(uuid.uuid4())
    sql(
        "INSERT INTO projects (project_id, client_id, project_name) VALUES (?, ?, ?)",
        (value, client_id, "Test Project"),
    )
    return value


@pytest.fixture(autouse=True)
def clean_invoices(sql):
    sql("DELETE FROM invoices")
    yield


def _invoice(client_id, project_id=None, **overrides):
    data = {
        "client_id": client_id,
        "project_id": project_id,
        "invoice_number": f"INV-{uuid.uuid4().hex[:10]}",
        "issue_date": date.today().isoformat(),
        "due_date": (date.today() + timedelta(days=30)).isoformat(),
        "total_amount": 100.0,
        "currency": "USD",
        "payment_status": "unpaid",
        "notes": "Test invoice",
    }
    data.update(overrides)
    return data


# --------------------------------------------------------------------------- #
# Create / read
# --------------------------------------------------------------------------- #
def test_add_and_get_invoice(crud, client_id, project_id):
    invoice_id = crud.add_invoice(_invoice(client_id, project_id))
    assert invoice_id is not None

    invoice = crud.get_invoice_by_id(invoice_id)
    assert invoice["invoice_id"] == invoice_id
    assert invoice["client_id"] == client_id
    assert invoice["project_id"] == project_id
    assert invoice["total_amount"] == 100.0
    assert invoice["currency"] == "USD"
    assert invoice["payment_status"] == "unpaid"
    assert invoice["created_at"] is not None


def test_add_invoice_requires_its_fields(crud, client_id):
    """client_id, invoice_number, issue_date, due_date, total_amount, currency."""
    for missing in ("client_id", "invoice_number", "issue_date", "due_date",
                    "total_amount", "currency"):
        data = _invoice(client_id)
        del data[missing]
        assert crud.add_invoice(data) is None, f"{missing} should be required"


def test_add_invoice_rejects_unknown_client(crud):
    """client_id has a foreign key, so an unknown client must not be stored."""
    assert crud.add_invoice(_invoice(str(uuid.uuid4()))) is None


def test_get_invoice_not_found(crud):
    assert crud.get_invoice_by_id(str(uuid.uuid4())) is None


def test_get_invoices_by_client_id(crud, client_id, sql):
    other_client = str(uuid.uuid4())
    sql(
        "INSERT INTO clients (client_id, client_name, project_identifier, "
        "default_base_folder_path) VALUES (?, ?, ?, ?)",
        (other_client, "Other Client", "OC1", f"/tmp/{other_client}"),
    )

    crud.add_invoice(_invoice(client_id, invoice_number="INV-A"))
    crud.add_invoice(_invoice(client_id, invoice_number="INV-B"))
    crud.add_invoice(_invoice(other_client, invoice_number="INV-C"))

    invoices = crud.get_invoices_by_client_id(client_id)
    assert sorted(i["invoice_number"] for i in invoices) == ["INV-A", "INV-B"]


def test_get_invoices_by_project_id(crud, client_id, project_id):
    crud.add_invoice(_invoice(client_id, project_id, invoice_number="INV-P1"))
    crud.add_invoice(_invoice(client_id, None, invoice_number="INV-NOPROJ"))

    invoices = crud.get_invoices_by_project_id(project_id)
    assert [i["invoice_number"] for i in invoices] == ["INV-P1"]


# --------------------------------------------------------------------------- #
# Update
# --------------------------------------------------------------------------- #
def test_update_invoice(crud, client_id):
    invoice_id = crud.add_invoice(_invoice(client_id))

    assert crud.update_invoice(invoice_id, {
        "payment_status": "paid",
        "payment_date": date.today().isoformat(),
        "total_amount": 250.0,
    }) is True

    invoice = crud.get_invoice_by_id(invoice_id)
    assert invoice["payment_status"] == "paid"
    assert invoice["total_amount"] == 250.0
    assert invoice["payment_date"] == date.today().isoformat()


def test_update_invoice_ignores_unknown_fields(crud, client_id):
    invoice_id = crud.add_invoice(_invoice(client_id))

    # No allowed field -> nothing to update.
    assert crud.update_invoice(invoice_id, {"not_a_column": 1}) is False
    assert crud.update_invoice(invoice_id, {}) is False


def test_update_invoice_not_found(crud):
    assert crud.update_invoice(str(uuid.uuid4()), {"payment_status": "paid"}) is False


# --------------------------------------------------------------------------- #
# Delete
# --------------------------------------------------------------------------- #
def test_delete_invoice(crud, client_id):
    invoice_id = crud.add_invoice(_invoice(client_id))

    assert crud.delete_invoice(invoice_id) is True
    assert crud.get_invoice_by_id(invoice_id) is None


def test_delete_invoice_not_found(crud):
    assert crud.delete_invoice(str(uuid.uuid4())) is False


# --------------------------------------------------------------------------- #
# Listing: filters, sorting, pagination
# --------------------------------------------------------------------------- #
def test_list_all_invoices_no_filters(crud, client_id):
    for number in ("INV-1", "INV-2", "INV-3"):
        crud.add_invoice(_invoice(client_id, invoice_number=number))

    assert len(crud.list_all_invoices()) == 3


def test_list_all_invoices_with_filters(crud, client_id, project_id):
    crud.add_invoice(_invoice(client_id, project_id, invoice_number="INV-PAID",
                              payment_status="paid"))
    crud.add_invoice(_invoice(client_id, project_id, invoice_number="INV-UNPAID",
                              payment_status="unpaid"))
    crud.add_invoice(_invoice(client_id, None, invoice_number="INV-OTHER-PROJECT"))

    paid = crud.list_all_invoices(filters={"payment_status": "paid"})
    assert [i["invoice_number"] for i in paid] == ["INV-PAID"]

    by_project = crud.list_all_invoices(filters={"project_id": project_id})
    assert sorted(i["invoice_number"] for i in by_project) == ["INV-PAID", "INV-UNPAID"]

    by_client = crud.list_all_invoices(filters={"client_id": client_id})
    assert len(by_client) == 3


def test_list_all_invoices_date_range_filters(crud, client_id):
    today = date.today()
    crud.add_invoice(_invoice(client_id, invoice_number="INV-OLD",
                              issue_date=(today - timedelta(days=60)).isoformat()))
    crud.add_invoice(_invoice(client_id, invoice_number="INV-RECENT",
                              issue_date=(today - timedelta(days=5)).isoformat()))

    recent = crud.list_all_invoices(filters={
        "issue_date_start": (today - timedelta(days=10)).isoformat(),
    })
    assert [i["invoice_number"] for i in recent] == ["INV-RECENT"]

    old = crud.list_all_invoices(filters={
        "issue_date_end": (today - timedelta(days=30)).isoformat(),
    })
    assert [i["invoice_number"] for i in old] == ["INV-OLD"]


def test_list_all_invoices_sorting(crud, client_id):
    today = date.today()
    crud.add_invoice(_invoice(client_id, invoice_number="INV-LOW",
                              total_amount=10.0,
                              issue_date=(today - timedelta(days=2)).isoformat()))
    crud.add_invoice(_invoice(client_id, invoice_number="INV-HIGH",
                              total_amount=900.0,
                              issue_date=today.isoformat()))

    by_amount = crud.list_all_invoices(sort_by="total_amount_asc")
    assert [i["invoice_number"] for i in by_amount] == ["INV-LOW", "INV-HIGH"]

    by_date = crud.list_all_invoices(sort_by="issue_date_desc")
    assert [i["invoice_number"] for i in by_date] == ["INV-HIGH", "INV-LOW"]


def test_list_all_invoices_invalid_sort_falls_back_to_default(crud, client_id):
    """An unsupported sort_by must not raise; it falls back to issue_date DESC."""
    today = date.today()
    crud.add_invoice(_invoice(client_id, invoice_number="INV-OLD",
                              issue_date=(today - timedelta(days=2)).isoformat()))
    crud.add_invoice(_invoice(client_id, invoice_number="INV-NEW",
                              issue_date=today.isoformat()))

    result = crud.list_all_invoices(sort_by="not_a_column_asc")
    assert [i["invoice_number"] for i in result] == ["INV-NEW", "INV-OLD"]


def test_list_all_invoices_pagination(crud, client_id):
    today = date.today()
    for index in range(5):
        crud.add_invoice(_invoice(
            client_id,
            invoice_number=f"INV-PAGE-{index}",
            issue_date=(today - timedelta(days=index)).isoformat(),
        ))

    first_page = crud.list_all_invoices(limit=2)
    assert len(first_page) == 2
    assert [i["invoice_number"] for i in first_page] == ["INV-PAGE-0", "INV-PAGE-1"]

    second_page = crud.list_all_invoices(limit=2, offset=2)
    assert [i["invoice_number"] for i in second_page] == ["INV-PAGE-2", "INV-PAGE-3"]

    # Offset without limit is supported (SQLite needs an explicit LIMIT -1).
    from_offset = crud.list_all_invoices(offset=4)
    assert [i["invoice_number"] for i in from_offset] == ["INV-PAGE-4"]
