"""
Tests for ``app/api/products.py``.

The previous version hand-built a ``Products`` table (PascalCase, with
``is_deleted`` / ``deleted_at`` columns the migrations never create) in an
in-memory database, then monkey-patched ``products_crud.get_db_connection`` —
an attribute that does not exist on that module, so setup died with
``AttributeError: module 'app.db.cruds.products.products_crud' has no attribute
'get_db_connection'``.

These tests run against a real, migrated SQLite database (Alembic head). The
cursor-based CRUDs get their connection from ``db.connection``, which is pointed
at the migrated file with ``set_db_config`` — the same mechanism the application
uses at startup, so no monkey-patching is involved.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/api/test_products_api.py -q
"""

import os
import sqlite3
import sys
import tempfile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../../')))

from app.api.products import router as products_router
from app.api.auth import get_current_active_user
from app.db import connection as db_connection
from app.db.cruds.products import products_crud
from app.api.models import UserInDB
from app.tests.db.alembic_db import migrate

conn = None
client = None
app = None


async def override_get_current_active_user() -> UserInDB:
    return UserInDB(
        username="testuser",
        email="test@example.com",
        full_name="Test User",
        role="admin",
        is_active=True,
        user_id="test_user_uuid",
    )


def setup_module(module):
    global conn, client, app

    tmpdir = tempfile.mkdtemp()
    db_path = os.path.join(tmpdir, "test.db")
    migrate(db_path)

    # Point the cursor-based CRUDs at the migrated database, exactly as the
    # application does at startup.
    db_connection.set_db_config({"database_type": "sqlite", "database_path": db_path})

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")

    app = FastAPI()
    app.include_router(products_router)
    app.dependency_overrides[get_current_active_user] = override_get_current_active_user
    client = TestClient(app)


def teardown_module(module):
    global conn
    if conn:
        conn.close()
        conn = None


def add_product_direct_db(name="Direct Product", code="DP001", price=10.0, lang="en"):
    data = {
        "product_name": name,
        "product_code": code,
        "base_unit_price": price,
        "language_code": lang,
        "description": "Test desc",
    }
    result = products_crud.add_product(data, conn=conn)
    assert result['success'], f"Failed to add product directly to DB: {result.get('error')}"
    # ``_manage_conn`` only commits when it opened the connection itself; with an
    # external ``conn=`` the caller owns the transaction. Without this commit the
    # API (which opens its own connection to the same file) never sees the row
    # and answers 404.
    conn.commit()
    return result['id']


# --- Test Cases ---

def test_create_product_api():
    product_data = {
        "product_name": "API Test Product",
        "product_code": "API001",
        "base_unit_price": 99.99,
        "description": "Tested via API",
        "language_code": "en",
        "category": "API_TEST"
    }
    response = client.post("/api/products", json=product_data)
    assert response.status_code == 201
    data = response.json()
    assert data["product_name"] == product_data["product_name"]
    assert data["product_code"] == product_data["product_code"]
    assert data["base_unit_price"] == product_data["base_unit_price"]
    assert "product_id" in data
    # Check if it's in the DB
    db_product = products_crud.get_product_by_id(data["product_id"], conn=conn)
    assert db_product is not None
    assert db_product["product_code"] == product_data["product_code"]

def test_create_product_duplicate_code_api():
    product_data1 = {
        "product_name": "API Unique Product 1",
        "product_code": "API_DUP001",
        "base_unit_price": 10.00,
        "language_code": "en"
    }
    response1 = client.post("/api/products", json=product_data1)
    assert response1.status_code == 201

    product_data2 = {
        "product_name": "API Unique Product 2",
        "product_code": "API_DUP001", # Same code
        "base_unit_price": 20.00,
        "language_code": "fr"
    }
    response2 = client.post("/api/products", json=product_data2)
    # CRUD add_product returns error for unique constraint violation,
    # and API endpoint converts this to HTTP 400
    assert response2.status_code == 400
    assert "violated" in response2.json()["detail"].lower() # Or specific message

def test_get_product_by_code_api_exists():
    product_code = "GET_BY_CODE_001"
    # Add product directly to DB for this test
    product_id = add_product_direct_db(name="Product for Code Get", code=product_code, price=25.0)

    response = client.get(f"/api/products/code/{product_code}")
    assert response.status_code == 200
    data = response.json()
    assert data["product_id"] == product_id
    assert data["product_code"] == product_code
    assert data["product_name"] == "Product for Code Get"

def test_get_product_by_code_api_not_exists():
    response = client.get("/api/products/code/NON_EXISTENT_CODE_XYZ")
    assert response.status_code == 404
    assert "not found" in response.json()["detail"]

def test_update_product_api():
    product_id = add_product_direct_db(name="Product to Update", code="PU001", price=50.0)

    update_payload = {
        "product_name": "Updated Product Name via API",
        "product_code": "PU001_UPDATED",
        "base_unit_price": 55.55,
        "description": "Updated Description"
        # language_code is not made optional in ProductUpdate in models.py, so it should be there or test will fail
        # Assuming models.py ProductUpdate makes most fields optional
    }
    response = client.put(f"/api/products/{product_id}", json=update_payload)
    assert response.status_code == 200 # Assuming PUT returns 200 on success
    data = response.json()
    assert data["product_name"] == update_payload["product_name"]
    assert data["product_code"] == update_payload["product_code"]
    assert data["base_unit_price"] == update_payload["base_unit_price"]
    assert data["description"] == update_payload["description"]

    # Verify in DB
    db_product = products_crud.get_product_by_id(product_id, conn=conn)
    assert db_product["product_name"] == update_payload["product_name"]
    assert db_product["product_code"] == update_payload["product_code"]

def test_update_product_api_non_existent():
    update_payload = {"product_name": "Trying to Update Non-existent"}
    response = client.put("/api/products/99999", json=update_payload) # Assuming 99999 doesn't exist
    assert response.status_code == 404 # API should return 404 if product not found for update

# Placeholder for more tests (e.g., specific field validations, edge cases)

# Example of how to run with pytest:
# Ensure pytest is installed: pip install pytest
# Run from the project root directory: pytest tests/api/test_products_api.py
