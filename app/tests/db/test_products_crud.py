"""
Tests for app/db/cruds/products/products_crud.py.

These tests were previously written against an API and a schema that no longer
exist:

* they called ``ProductsCRUD().add_product(data, conn=...)``, while the module
  exposes plain *functions* (``add_product(product_data, conn=...)``);
* they created their own ``Products`` / ``ProductDimensions`` /
  ``ProductEquivalencies`` tables instead of using the migrated schema.

``add_product`` returns ``{'success': True, 'id': ...}`` (or
``{'success': False, 'error': ...}``) because that is what the API and the GUI
callers read; ``_add`` below unwraps the id for these tests. ``product_code`` is
a real column since migration ``c6f1a8d3e5b2``.

They now run against a real, migrated SQLite database (Alembic head) and the
real function signatures, so they exercise the same schema the application uses.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/db/test_products_crud.py -q
"""

import os
import subprocess
import sys

import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


@pytest.fixture(scope="module")
def conn(tmp_path_factory):
    """A raw sqlite3 connection to a freshly migrated database."""
    db_path = str(tmp_path_factory.mktemp("products") / "test.db")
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
    from app.db.cruds.products import products_crud
    return products_crud


@pytest.fixture(autouse=True)
def clean_products(conn):
    """Each test starts from an empty products table."""
    conn.execute("DELETE FROM product_equivalencies")
    conn.execute("DELETE FROM product_dimensions")
    conn.execute("DELETE FROM products")
    conn.commit()
    yield


def _product(name="Test Product", **overrides):
    data = {
        "product_name": name,
        "description": "A test product",
        "category": "Category A",
        "base_unit_price": 19.99,
        "language_code": "en",
    }
    data.update(overrides)
    return data


def _add(crud, data, conn=None):
    """Calls ``add_product`` and returns the new id (or None on failure).

    ``add_product`` returns a ``{'success': ..., 'id': ...}`` dict because the
    API and the GUI read it that way; these tests only need the id.
    """
    result = crud.add_product(data, conn=conn)
    return result["id"] if result.get("success") else None


# --------------------------------------------------------------------------- #
# Create
# --------------------------------------------------------------------------- #
def test_add_product_success(conn, crud):
    product_id = _add(crud, _product(), conn=conn)
    assert product_id is not None

    row = conn.execute(
        "SELECT * FROM products WHERE product_id = ?", (product_id,)
    ).fetchone()
    assert row is not None
    assert row["product_name"] == "Test Product"
    assert row["base_unit_price"] == 19.99
    assert row["is_deleted"] in (0, False)
    assert row["created_at"] and row["updated_at"]


def test_add_product_defaults_language_and_active(conn, crud):
    """language_code is NOT NULL: a missing value must not break the insert."""
    product_id = _add(crud, 
        {"product_name": "No Lang", "base_unit_price": 5.0}, conn=conn
    )
    assert product_id is not None
    row = conn.execute(
        "SELECT language_code, is_active FROM products WHERE product_id = ?",
        (product_id,),
    ).fetchone()
    assert row["language_code"] == "fr"
    assert row["is_active"] in (1, True)


def test_add_product_ignores_unknown_keys(conn, crud):
    """
    A key that is not a column of `products` must not make the insert fail.

    The production dialogs and the products API send `product_code`, which the
    schema does not have; the old implementation put it in the INSERT and every
    call raised `no such column: product_code`.
    """
    product_id = _add(crud, 
        _product("With Unknown Key", product_code="TP001"), conn=conn
    )
    assert product_id is not None


def test_add_product_missing_name_is_rejected_by_schema(conn, crud):
    """product_name is NOT NULL, so the insert must fail and return None."""
    assert _add(crud, {"base_unit_price": 1.0}, conn=conn) is None


# --------------------------------------------------------------------------- #
# Read
# --------------------------------------------------------------------------- #
def test_get_product_by_id(conn, crud):
    product_id = _add(crud, _product("Get By Id"), conn=conn)

    found = crud.get_product_by_id(product_id, conn=conn)
    assert found is not None
    assert found["product_name"] == "Get By Id"


def test_get_product_by_id_not_found(conn, crud):
    assert crud.get_product_by_id(999_999, conn=conn) is None


def test_get_product_by_name(conn, crud):
    _add(crud, _product("Named Product"), conn=conn)

    found = crud.get_product_by_name("Named Product", conn=conn)
    assert found is not None
    assert found["product_name"] == "Named Product"
    assert crud.get_product_by_name("Absent", conn=conn) is None


def test_get_all_products_pagination_and_ordering(conn, crud):
    for name in ("Alpha", "Bravo", "Charlie"):
        _add(crud, _product(name), conn=conn)

    everything = crud.get_all_products(conn=conn)
    assert [p["product_name"] for p in everything] == ["Alpha", "Bravo", "Charlie"]

    first_page = crud.get_all_products(conn=conn, skip=0, limit=2)
    assert [p["product_name"] for p in first_page] == ["Alpha", "Bravo"]

    second_page = crud.get_all_products(conn=conn, skip=2, limit=2)
    assert [p["product_name"] for p in second_page] == ["Charlie"]


def test_get_all_products_is_active_filter(conn, crud):
    _add(crud, _product("Active One", is_active=True), conn=conn)
    _add(crud, _product("Inactive One", is_active=False), conn=conn)

    active = crud.get_all_products(conn=conn, filters={"is_active": True})
    assert [p["product_name"] for p in active] == ["Active One"]

    inactive = crud.get_all_products(conn=conn, filters={"is_active": False})
    assert [p["product_name"] for p in inactive] == ["Inactive One"]


def test_get_products_by_name_pattern(conn, crud):
    _add(crud, _product("Blue Widget"), conn=conn)
    _add(crud, _product("Red Widget"), conn=conn)
    _add(crud, _product("Green Gadget"), conn=conn)

    widgets = crud.get_products_by_name_pattern("Widget", conn=conn)
    assert sorted(p["product_name"] for p in widgets) == ["Blue Widget", "Red Widget"]


def test_get_total_products_count(conn, crud):
    assert crud.get_total_products_count(conn=conn) == 0

    _add(crud, _product("Counted 1"), conn=conn)
    _add(crud, _product("Counted 2"), conn=conn)
    assert crud.get_total_products_count(conn=conn) == 2

    # A soft-deleted product is excluded by default and included on demand.
    deleted_id = _add(crud, _product("Counted 3"), conn=conn)
    crud.delete_product(deleted_id, conn=conn)
    assert crud.get_total_products_count(conn=conn) == 2
    assert crud.get_total_products_count(conn=conn, include_deleted=True) == 3


# --------------------------------------------------------------------------- #
# Update
# --------------------------------------------------------------------------- #
def test_update_product(conn, crud):
    product_id = _add(crud, _product("Before"), conn=conn)

    assert crud.update_product(
        product_id, {"product_name": "After", "base_unit_price": 42.0}, conn=conn
    ) is True

    updated = crud.get_product_by_id(product_id, conn=conn)
    assert updated["product_name"] == "After"
    assert updated["base_unit_price"] == 42.0


def test_update_product_ignores_unknown_keys(conn, crud):
    """
    An unknown key must be ignored, not written and not fatal.

    `update_product` always refreshes `updated_at`, so the call reports success;
    what matters is that the row's real columns are untouched and that no
    `no such column` error is raised.
    """
    product_id = _add(crud, _product("Untouched"), conn=conn)

    assert crud.update_product(product_id, {"product_code": "X"}, conn=conn) is True

    row = conn.execute(
        "SELECT product_name, base_unit_price FROM products WHERE product_id = ?",
        (product_id,),
    ).fetchone()
    assert row["product_name"] == "Untouched"
    assert row["base_unit_price"] == 19.99


def test_update_product_non_existent(conn, crud):
    assert crud.update_product(999_999, {"product_name": "Ghost"}, conn=conn) is False


# --------------------------------------------------------------------------- #
# Soft delete
# --------------------------------------------------------------------------- #
def test_delete_product_is_a_soft_delete(conn, crud):
    product_id = _add(crud, _product("To Delete"), conn=conn)

    assert crud.delete_product(product_id, conn=conn) is True

    row = conn.execute(
        "SELECT is_deleted, is_active, deleted_at FROM products WHERE product_id = ?",
        (product_id,),
    ).fetchone()
    assert row["is_deleted"] in (1, True)
    assert row["is_active"] in (0, False)
    assert row["deleted_at"] is not None

    # Hidden by default, visible on demand.
    assert crud.get_product_by_id(product_id, conn=conn) is None
    assert crud.get_product_by_id(product_id, conn=conn, include_deleted=True) is not None
    assert crud.get_all_products(conn=conn) == []
    assert len(crud.get_all_products(conn=conn, include_deleted=True)) == 1


def test_delete_product_non_existent(conn, crud):
    assert crud.delete_product(999_999, conn=conn) is False
