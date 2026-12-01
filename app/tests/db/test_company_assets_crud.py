"""
Tests for app/db/cruds/misc/company_assets_crud.py.

The previous version of this file created its own ``CompanyAssets`` table
(PascalCase) with a hand-written DDL, so it tested a schema the application
never uses — and it called ``get_assets``, a name the module did not define.

The tests now run against a real, migrated SQLite database (Alembic head) and
the real function names, so they exercise the same schema the application uses.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/db/test_company_assets_crud.py -q
"""

import os
import sqlite3
import subprocess
import sys
import uuid

import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


@pytest.fixture(scope="module")
def conn(tmp_path_factory):
    """A raw sqlite3 connection to a freshly migrated database."""
    db_path = str(tmp_path_factory.mktemp("assets") / "test.db")
    env = os.environ.copy()
    env["ALEMBIC_DATABASE_URL"] = f"sqlite:///{db_path}"
    env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=PROJECT_ROOT, env=env, check=True, capture_output=True,
    )

    from app.db.connection import get_raw_sqlite_connection
    connection = get_raw_sqlite_connection(db_path)
    yield connection
    connection.close()


@pytest.fixture()
def crud():
    from app.db.cruds.misc import company_assets_crud
    return company_assets_crud


@pytest.fixture(autouse=True)
def clean_assets(conn):
    conn.execute("DELETE FROM company_assets")
    conn.commit()
    yield


def _asset(name="Test Laptop", **overrides):
    data = {
        "asset_name": name,
        "asset_type": "Electronics",
        "serial_number": f"SN{uuid.uuid4().hex[:10]}",
        "current_status": "In Stock",
        "description": "A standard test laptop.",
        "purchase_date": "2023-01-15",
        "purchase_value": 1200.50,
        "notes": "Initial stock entry.",
    }
    data.update(overrides)
    return data


# --------------------------------------------------------------------------- #
# Create
# --------------------------------------------------------------------------- #
def test_add_asset_success(conn, crud):
    asset_id = crud.add_asset(_asset(), conn=conn)
    assert asset_id is not None
    assert isinstance(asset_id, str)

    fetched = crud.get_asset_by_id(asset_id, conn=conn)
    assert fetched["asset_name"] == "Test Laptop"
    assert fetched["serial_number"] is not None
    assert fetched["is_deleted"] in (0, False)
    assert fetched["created_at"] is not None
    assert fetched["updated_at"] is not None


def test_add_asset_required_fields(conn, crud):
    """asset_name, asset_type and current_status are mandatory."""
    assert crud.add_asset({"asset_type": "Type", "current_status": "Status"}, conn=conn) is None
    assert crud.add_asset({"asset_name": "Name", "current_status": "Status"}, conn=conn) is None
    assert crud.add_asset({"asset_name": "Name", "asset_type": "Type"}, conn=conn) is None


def test_add_asset_duplicate_serial_number_is_rejected(conn, crud):
    """
    ``serial_number`` is UNIQUE in the schema, and ``add_asset`` re-raises the
    ``IntegrityError`` on purpose so the API can answer 409 instead of a generic
    500. This test pins that contract.

    It used to assert the opposite ("no UNIQUE constraint, both rows exist"),
    which described the schema before the constraint was added.
    """
    serial = f"SN-DUP-{uuid.uuid4().hex[:6]}"
    first = crud.add_asset(_asset("First", serial_number=serial), conn=conn)
    assert first is not None

    with pytest.raises(sqlite3.IntegrityError):
        crud.add_asset(_asset("Second", serial_number=serial), conn=conn)

    # The rejected insert left nothing behind.
    assert len(crud.get_all_assets(filters={"serial_number": serial}, conn=conn)) == 1


# --------------------------------------------------------------------------- #
# Read
# --------------------------------------------------------------------------- #
def test_get_asset_by_id_existing(conn, crud):
    asset_id = crud.add_asset(_asset(), conn=conn)

    fetched = crud.get_asset_by_id(asset_id, conn=conn)
    assert fetched["asset_id"] == asset_id
    assert fetched["asset_name"] == "Test Laptop"


def test_get_asset_by_id_non_existent(conn, crud):
    assert crud.get_asset_by_id(str(uuid.uuid4()), conn=conn) is None


def test_get_asset_by_id_soft_deleted(conn, crud):
    asset_id = crud.add_asset(_asset(), conn=conn)
    crud.delete_asset(asset_id, conn=conn)

    assert crud.get_asset_by_id(asset_id, conn=conn) is None

    fetched_deleted = crud.get_asset_by_id(asset_id, include_deleted=True, conn=conn)
    assert fetched_deleted["asset_id"] == asset_id
    assert fetched_deleted["is_deleted"] in (1, True)


def test_get_all_assets_basic(conn, crud):
    crud.add_asset(_asset("Laptop A"), conn=conn)
    crud.add_asset(_asset("Laptop B"), conn=conn)

    assert len(crud.get_all_assets(conn=conn)) == 2


def test_get_all_assets_filtering(conn, crud):
    crud.add_asset(_asset("Laptop", asset_type="Laptop", current_status="In Use",
                          serial_number="SN-LAP"), conn=conn)
    crud.add_asset(_asset("Monitor", asset_type="Monitor", current_status="In Stock",
                          serial_number="SN-MON"), conn=conn)

    laptops = crud.get_all_assets(filters={"asset_type": "Laptop"}, conn=conn)
    assert [a["asset_name"] for a in laptops] == ["Laptop"]

    in_stock = crud.get_all_assets(filters={"current_status": "In Stock"}, conn=conn)
    assert [a["asset_name"] for a in in_stock] == ["Monitor"]

    # serial_number is part of the filter contract and must really be applied.
    by_serial = crud.get_all_assets(filters={"serial_number": "SN-LAP"}, conn=conn)
    assert [a["asset_name"] for a in by_serial] == ["Laptop"]


def test_get_all_assets_include_deleted(conn, crud):
    active_id = crud.add_asset(_asset("Active Asset"), conn=conn)
    deleted_id = crud.add_asset(_asset("Deleted Asset"), conn=conn)
    crud.delete_asset(deleted_id, conn=conn)

    active = crud.get_all_assets(conn=conn)
    assert [a["asset_id"] for a in active] == [active_id]

    everything = crud.get_all_assets(include_deleted=True, conn=conn)
    assert len(everything) == 2


def test_get_all_assets_is_deleted_filter(conn, crud):
    """The camera widget filters on is_deleted directly."""
    crud.add_asset(_asset("Camera A", asset_type="Camera"), conn=conn)
    deleted_id = crud.add_asset(_asset("Camera B", asset_type="Camera"), conn=conn)
    crud.delete_asset(deleted_id, conn=conn)

    cameras = crud.get_all_assets(filters={"asset_type": "Camera", "is_deleted": 0}, conn=conn)
    assert [a["asset_name"] for a in cameras] == ["Camera A"]


def test_get_all_assets_pagination(conn, crud):
    for i in range(5):
        crud.add_asset(_asset(f"Asset {i}", serial_number=f"SN-PAG{i}"), conn=conn)

    assert len(crud.get_all_assets(limit=2, conn=conn)) == 2
    assert len(crud.get_all_assets(limit=2, offset=2, conn=conn)) == 2
    assert len(crud.get_all_assets(limit=10, offset=4, conn=conn)) == 1


def test_get_assets_alias_exists(conn, crud):
    """
    `app/api/assets.py` calls `get_assets`; the name must exist or the assets
    list endpoint answers 500 with an AttributeError.
    """
    crud.add_asset(_asset("Aliased"), conn=conn)
    assert len(crud.get_assets(conn=conn)) == 1


# --------------------------------------------------------------------------- #
# Update
# --------------------------------------------------------------------------- #
def test_update_asset_success(conn, crud):
    asset_id = crud.add_asset(_asset(), conn=conn)

    assert crud.update_asset(asset_id, {
        "asset_name": "Updated Laptop Name", "current_status": "In Repair",
    }, conn=conn) is True

    fetched = crud.get_asset_by_id(asset_id, conn=conn)
    assert fetched["asset_name"] == "Updated Laptop Name"
    assert fetched["current_status"] == "In Repair"


def test_update_asset_non_existent(conn, crud):
    assert crud.update_asset(str(uuid.uuid4()), {"asset_name": "Ghost"}, conn=conn) is False


def test_update_asset_soft_delete(conn, crud):
    asset_id = crud.add_asset(_asset(), conn=conn)

    assert crud.update_asset(asset_id, {"is_deleted": 1}, conn=conn) is True

    fetched = crud.get_asset_by_id(asset_id, include_deleted=True, conn=conn)
    assert fetched["is_deleted"] in (1, True)
    assert fetched["deleted_at"] is not None


def test_update_asset_restore_soft_deleted(conn, crud):
    asset_id = crud.add_asset(_asset(), conn=conn)
    crud.update_asset(asset_id, {"is_deleted": 1}, conn=conn)

    assert crud.update_asset(asset_id, {
        "is_deleted": 0, "current_status": "Restored from Deletion",
    }, conn=conn) is True

    fetched = crud.get_asset_by_id(asset_id, conn=conn)
    assert fetched["is_deleted"] in (0, False)
    assert fetched["deleted_at"] is None
    assert fetched["current_status"] == "Restored from Deletion"


# --------------------------------------------------------------------------- #
# Delete
# --------------------------------------------------------------------------- #
def test_delete_asset_is_a_soft_delete(conn, crud):
    asset_id = crud.add_asset(_asset(), conn=conn)

    assert crud.delete_asset(asset_id, conn=conn) is True

    soft_deleted = crud.get_asset_by_id(asset_id, include_deleted=True, conn=conn)
    assert soft_deleted["is_deleted"] in (1, True)
    assert soft_deleted["deleted_at"] is not None
    assert crud.get_asset_by_id(asset_id, conn=conn) is None


def test_delete_asset_non_existent(conn, crud):
    assert crud.delete_asset(str(uuid.uuid4()), conn=conn) is False
