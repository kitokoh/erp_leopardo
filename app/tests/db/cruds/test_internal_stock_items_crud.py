"""
Tests for ``app/db/cruds/products/internal_stock_items_crud.py``.

The previous version tested a table that does not exist: it inserted
``manufacturer``, ``supplier``, ``current_stock_level``, ``custom_fields``,
``is_deleted`` and ``deleted_at``, and asserted soft-delete behaviour the schema
has no column for. It also could not call the CRUD at all — ``_manage_conn``
passes ``conn`` as a keyword while the methods declared it positionally, so every
call raised ``TypeError: got multiple values for argument 'conn'``.

These tests run against a real, migrated SQLite database (Alembic head) and the
real columns.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/db/cruds/test_internal_stock_items_crud.py -q
"""

import uuid

import pytest

from app.db.cruds.products import internal_stock_items_crud as stock
from app.tests.db.alembic_db import migrated_sqlite  # noqa: F401 - fixture


def _unique(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


@pytest.fixture()
def sample_items(migrated_sqlite):
    """Three items in two categories, for the listing tests."""
    conn = migrated_sqlite
    category = _unique("cat")
    created = []
    for index in range(3):
        result = stock.add_item(
            {
                "item_name": f"Vis {index}",
                "item_code": _unique(f"VIS{index}"),
                "category": category if index < 2 else _unique("other"),
                "quantity": index + 1,
            },
            conn=conn,
        )
        assert result["success"] is True
        created.append(result["id"])
    return {"ids": created, "category": category}


def test_add_item_minimal(migrated_sqlite):
    conn = migrated_sqlite
    result = stock.add_item({"item_name": "Écrou M8"}, conn=conn)

    assert result["success"] is True
    item = stock.get_item_by_id(result["id"], conn=conn)
    assert item["item_name"] == "Écrou M8"
    assert item["item_code"] is None


def test_add_item_full(migrated_sqlite):
    conn = migrated_sqlite
    code = _unique("REF")
    result = stock.add_item(
        {
            "item_name": "Tôle acier 2mm",
            "item_code": code,
            "category": "Matière",
            "description": "Tôle laminée à froid",
            "quantity": 12.5,
            "unit_of_measure": "m2",
        },
        conn=conn,
    )
    assert result["success"] is True

    item = stock.get_item_by_id(result["id"], conn=conn)
    assert item["item_code"] == code
    assert item["category"] == "Matière"
    assert item["quantity"] == 12.5
    assert item["unit_of_measure"] == "m2"


def test_add_item_requires_a_name(migrated_sqlite):
    conn = migrated_sqlite
    result = stock.add_item({"item_code": "SANS-NOM"}, conn=conn)
    assert result["success"] is False
    assert "name" in result["error"].lower()


def test_add_item_duplicate_code(migrated_sqlite):
    conn = migrated_sqlite
    code = _unique("DUP")
    assert stock.add_item({"item_name": "A", "item_code": code}, conn=conn)["success"] is True

    duplicate = stock.add_item({"item_name": "B", "item_code": code}, conn=conn)
    assert duplicate["success"] is False
    assert "already exists" in duplicate["error"]


def test_get_item_by_id(migrated_sqlite):
    conn = migrated_sqlite
    item_id = stock.add_item({"item_name": "Rondelle"}, conn=conn)["id"]

    item = stock.get_item_by_id(item_id, conn=conn)
    assert item is not None
    assert item["item_id"] == item_id


def test_get_item_by_id_non_existent(migrated_sqlite):
    conn = migrated_sqlite
    assert stock.get_item_by_id(str(uuid.uuid4()), conn=conn) is None


def test_get_item_by_code(migrated_sqlite):
    conn = migrated_sqlite
    code = _unique("BYCODE")
    item_id = stock.add_item({"item_name": "Boulon", "item_code": code}, conn=conn)["id"]

    item = stock.get_item_by_code(code, conn=conn)
    assert item is not None
    assert item["item_id"] == item_id


def test_get_item_by_code_non_existent(migrated_sqlite):
    conn = migrated_sqlite
    assert stock.get_item_by_code("INEXISTANT", conn=conn) is None


def test_get_items_no_filters(migrated_sqlite, sample_items):
    conn = migrated_sqlite
    items = stock.get_items(conn=conn)
    ids = {item["item_id"] for item in items}
    assert set(sample_items["ids"]).issubset(ids)


def test_get_items_filter_category(migrated_sqlite, sample_items):
    conn = migrated_sqlite
    items = stock.get_items(filters={"category": sample_items["category"]}, conn=conn)
    assert len(items) == 2
    assert all(item["category"] == sample_items["category"] for item in items)


def test_get_items_filter_item_name_like(migrated_sqlite, sample_items):
    conn = migrated_sqlite
    items = stock.get_items(filters={"item_name": "Vis"}, conn=conn)
    assert len(items) >= 3
    assert all("Vis" in item["item_name"] for item in items)


def test_get_items_pagination(migrated_sqlite, sample_items):
    conn = migrated_sqlite
    first_page = stock.get_items(limit=2, offset=0, conn=conn)
    assert len(first_page) == 2

    second_page = stock.get_items(limit=2, offset=2, conn=conn)
    assert len(second_page) >= 1
    # The two pages must not overlap.
    assert {item["item_id"] for item in first_page}.isdisjoint(
        {item["item_id"] for item in second_page}
    )


def test_update_item_fields(migrated_sqlite):
    conn = migrated_sqlite
    item_id = stock.add_item({"item_name": "Avant", "quantity": 1}, conn=conn)["id"]

    assert stock.update_item(item_id, {"item_name": "Après", "quantity": 7}, conn=conn)["success"] is True

    item = stock.get_item_by_id(item_id, conn=conn)
    assert item["item_name"] == "Après"
    assert item["quantity"] == 7


def test_update_item_ignores_unknown_fields(migrated_sqlite):
    """A caller cannot write a column that is not part of the item."""
    conn = migrated_sqlite
    item_id = stock.add_item({"item_name": "Protégé"}, conn=conn)["id"]

    result = stock.update_item(item_id, {"is_deleted": True}, conn=conn)
    assert result["success"] is False
    assert "No valid fields" in result["error"]


def test_update_non_existent_item(migrated_sqlite):
    conn = migrated_sqlite
    result = stock.update_item(str(uuid.uuid4()), {"item_name": "Fantôme"}, conn=conn)
    assert result["success"] is False


def test_delete_item(migrated_sqlite):
    conn = migrated_sqlite
    item_id = stock.add_item({"item_name": "À supprimer"}, conn=conn)["id"]

    assert stock.delete_item(item_id, conn=conn)["success"] is True
    assert stock.get_item_by_id(item_id, conn=conn) is None


def test_delete_non_existent_item(migrated_sqlite):
    conn = migrated_sqlite
    assert stock.delete_item(str(uuid.uuid4()), conn=conn)["success"] is False


def test_get_total_items_count(migrated_sqlite, sample_items):
    conn = migrated_sqlite
    total = stock.get_total_items_count(conn=conn)
    assert total >= 3

    filtered = stock.get_total_items_count(filters={"category": sample_items["category"]}, conn=conn)
    assert filtered == 2
