"""
Tests for the money transfer agents CRUD.

The previous version of this file called ``initialize_database()`` with no
argument (it now requires ``app_config``), patched ``config.DATABASE_PATH`` — a
module that does not exist — and queried PascalCase tables (``Countries``,
``Cities``, ``MoneyTransferAgents``) that the migrations never create. Every
test died at setup.

These tests run against a real, Alembic-migrated SQLite database. The CRUD under
test speaks the DB-API, so it gets a raw ``sqlite3`` connection; the country and
city prerequisites are inserted directly, because ``locations_crud`` is written
against a SQLAlchemy ``Session`` and mixing the two in one fixture would only
test the mismatch.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/db/cruds/test_money_transfer_agents_crud.py -q
"""

import time
import uuid
from datetime import datetime, timezone

import pytest

from app.db.cruds.misc.money_transfer_agents_crud import (
    add_money_transfer_agent,
    delete_money_transfer_agent,
    get_all_money_transfer_agents,
    get_money_transfer_agent_by_id,
    update_money_transfer_agent,
)
from app.tests.db.alembic_db import migrated_sqlite  # noqa: F401 - fixture


@pytest.fixture()
def db_connection(migrated_sqlite):
    """A migrated database in autocommit mode."""
    connection = migrated_sqlite
    connection.isolation_level = None
    return connection


def _add_country(conn, name: str) -> int:
    now = datetime.now(timezone.utc).isoformat()
    cursor = conn.execute(
        "INSERT INTO countries (country_name, created_at, updated_at) VALUES (?, ?, ?)",
        (name, now, now),
    )
    return cursor.lastrowid


def _add_city(conn, country_id: int, name: str) -> int:
    now = datetime.now(timezone.utc).isoformat()
    cursor = conn.execute(
        "INSERT INTO cities (country_id, city_name, created_at, updated_at) VALUES (?, ?, ?, ?)",
        (country_id, name, now, now),
    )
    return cursor.lastrowid


def create_prerequisites(conn) -> dict:
    country_id = _add_country(conn, f"Testland {uuid.uuid4().hex[:6]}")
    city_id = _add_city(conn, country_id, f"Testville {uuid.uuid4().hex[:6]}")
    return {"country_id": country_id, "city_id": city_id}


# --------------------------------------------------------------------------- #
# Create
# --------------------------------------------------------------------------- #
def test_add_money_transfer_agent_success(db_connection):
    prereqs = create_prerequisites(db_connection)
    agent_data = {
        "name": "Test Agent Bank",
        "agent_type": "Bank",
        "phone_number": "1234567890",
        "email": "bankagent@example.com",
        "country_id": prereqs["country_id"],
        "city_id": prereqs["city_id"],
    }

    result = add_money_transfer_agent(agent_data, conn=db_connection)
    assert result["success"]
    agent_id = result["agent_id"]

    row = db_connection.execute(
        "SELECT * FROM money_transfer_agents WHERE agent_id = ?", (agent_id,)
    ).fetchone()
    assert row is not None
    assert row["name"] == agent_data["name"]
    assert row["agent_type"] == agent_data["agent_type"]
    assert row["phone_number"] == agent_data["phone_number"]
    assert row["email"] == agent_data["email"]
    # SQLite hands integer columns back as text when the column has no declared
    # affinity, so compare numerically.
    assert int(row["country_id"]) == agent_data["country_id"]
    assert int(row["city_id"]) == agent_data["city_id"]
    assert int(row["is_deleted"]) == 0
    assert row["created_at"] is not None
    assert row["updated_at"] is not None
    datetime.fromisoformat(row["created_at"].replace("Z", "+00:00"))
    datetime.fromisoformat(row["updated_at"].replace("Z", "+00:00"))


def test_add_money_transfer_agent_required_fields(db_connection):
    result = add_money_transfer_agent({"agent_type": "Individual Agent"}, conn=db_connection)
    assert not result["success"]
    assert "Missing required field: name" in result["error"]

    result = add_money_transfer_agent({"name": "Agent No Type"}, conn=db_connection)
    assert not result["success"]
    assert "Missing required field: agent_type" in result["error"]

    result = add_money_transfer_agent(
        {"name": "Agent Invalid Type", "agent_type": "InvalidType"}, conn=db_connection
    )
    assert not result["success"]
    assert "Invalid agent_type" in result["error"]


# --------------------------------------------------------------------------- #
# Read
# --------------------------------------------------------------------------- #
def test_get_money_transfer_agent_by_id(db_connection):
    prereqs = create_prerequisites(db_connection)
    agent_id = add_money_transfer_agent(
        {
            "name": "Fetch Me Agent", "agent_type": "Other",
            "country_id": prereqs["country_id"], "city_id": prereqs["city_id"],
        },
        conn=db_connection,
    )["agent_id"]

    fetched = get_money_transfer_agent_by_id(agent_id, conn=db_connection)
    assert fetched is not None
    assert fetched["agent_id"] == agent_id
    assert fetched["name"] == "Fetch Me Agent"

    assert get_money_transfer_agent_by_id(str(uuid.uuid4()), conn=db_connection) is None

    delete_money_transfer_agent(agent_id, conn=db_connection)

    assert get_money_transfer_agent_by_id(
        agent_id, conn=db_connection, include_deleted=False
    ) is None
    included = get_money_transfer_agent_by_id(agent_id, conn=db_connection, include_deleted=True)
    assert included is not None
    assert included["is_deleted"] == 1


def test_get_all_money_transfer_agents(db_connection):
    prereqs = create_prerequisites(db_connection)
    country1_id, city1_id = prereqs["country_id"], prereqs["city_id"]

    country2_id = _add_country(db_connection, f"Otherland {uuid.uuid4().hex[:6]}")
    city2_id = _add_city(db_connection, country2_id, f"Otherville {uuid.uuid4().hex[:6]}")

    agent1_id = add_money_transfer_agent(
        {"name": "Agent Alpha Bank", "agent_type": "Bank",
         "country_id": country1_id, "city_id": city1_id},
        conn=db_connection,
    )["agent_id"]
    add_money_transfer_agent(
        {"name": "Agent Beta Individual", "agent_type": "Individual Agent",
         "country_id": country2_id, "city_id": city2_id},
        conn=db_connection,
    )
    add_money_transfer_agent(
        {"name": "Agent Gamma Other", "agent_type": "Other",
         "country_id": country1_id, "city_id": city1_id},
        conn=db_connection,
    )

    assert len(get_all_money_transfer_agents(conn=db_connection)) == 3

    bank_agents = get_all_money_transfer_agents(
        filters={"agent_type": "Bank"}, conn=db_connection
    )
    assert len(bank_agents) == 1
    assert bank_agents[0]["name"] == "Agent Alpha Bank"

    assert len(get_all_money_transfer_agents(
        filters={"country_id": country1_id}, conn=db_connection
    )) == 2

    city2_agents = get_all_money_transfer_agents(
        filters={"city_id": city2_id}, conn=db_connection
    )
    assert len(city2_agents) == 1
    assert city2_agents[0]["name"] == "Agent Beta Individual"

    gamma_agents = get_all_money_transfer_agents(
        filters={"name": "Gamma"}, conn=db_connection
    )
    assert len(gamma_agents) == 1
    assert gamma_agents[0]["name"] == "Agent Gamma Other"

    delete_money_transfer_agent(agent1_id, conn=db_connection)
    assert len(get_all_money_transfer_agents(conn=db_connection, include_deleted=False)) == 2
    assert len(get_all_money_transfer_agents(conn=db_connection, include_deleted=True)) == 3

    assert len(get_all_money_transfer_agents(
        conn=db_connection, include_deleted=True, limit=1, offset=0
    )) == 1
    assert len(get_all_money_transfer_agents(
        conn=db_connection, include_deleted=True, limit=2, offset=1
    )) == 2


# --------------------------------------------------------------------------- #
# Update
# --------------------------------------------------------------------------- #
def test_update_money_transfer_agent(db_connection):
    prereqs = create_prerequisites(db_connection)
    agent_id = add_money_transfer_agent(
        {"name": "Original Name", "agent_type": "Bank", "country_id": prereqs["country_id"]},
        conn=db_connection,
    )["agent_id"]

    original = db_connection.execute(
        "SELECT * FROM money_transfer_agents WHERE agent_id = ?", (agent_id,)
    ).fetchone()
    original_created_at = original["created_at"]
    original_updated_at = original["updated_at"]

    time.sleep(0.01)
    update_result = update_money_transfer_agent(
        agent_id,
        {"name": "Updated Name", "email": "updated@example.com", "phone_number": "0000000000"},
        conn=db_connection,
    )
    assert update_result["success"]
    assert update_result["updated_count"] == 1

    updated = get_money_transfer_agent_by_id(agent_id, conn=db_connection, include_deleted=True)
    assert updated["name"] == "Updated Name"
    assert updated["email"] == "updated@example.com"
    assert updated["phone_number"] == "0000000000"
    assert updated["created_at"] == original_created_at
    assert updated["updated_at"] > original_updated_at

    non_existent = update_money_transfer_agent(
        str(uuid.uuid4()), {"name": "Ghost"}, conn=db_connection
    )
    assert not non_existent["success"]
    assert non_existent.get("updated_count", 0) == 0

    time.sleep(0.01)
    soft_delete = update_money_transfer_agent(agent_id, {"is_deleted": 1}, conn=db_connection)
    assert soft_delete["success"]
    deleted = get_money_transfer_agent_by_id(agent_id, conn=db_connection, include_deleted=True)
    assert deleted["is_deleted"] == 1
    assert deleted["deleted_at"] is not None
    assert deleted["updated_at"] > updated["updated_at"]

    time.sleep(0.01)
    recover = update_money_transfer_agent(agent_id, {"is_deleted": 0}, conn=db_connection)
    assert recover["success"]
    recovered = get_money_transfer_agent_by_id(agent_id, conn=db_connection, include_deleted=True)
    assert recovered["is_deleted"] == 0
    assert recovered["deleted_at"] is None
    assert recovered["updated_at"] > deleted["updated_at"]

    invalid = update_money_transfer_agent(
        agent_id, {"agent_type": "SuperAgent"}, conn=db_connection
    )
    assert not invalid["success"]
    assert "Invalid agent_type" in invalid.get("error", "")


# --------------------------------------------------------------------------- #
# Delete
# --------------------------------------------------------------------------- #
def test_delete_money_transfer_agent(db_connection):
    prereqs = create_prerequisites(db_connection)
    agent_id = add_money_transfer_agent(
        {"name": "To Be Deleted", "agent_type": "Individual Agent",
         "country_id": prereqs["country_id"]},
        conn=db_connection,
    )["agent_id"]

    original = get_money_transfer_agent_by_id(agent_id, conn=db_connection, include_deleted=True)
    original_updated_at = original["updated_at"]

    time.sleep(0.01)
    assert delete_money_transfer_agent(agent_id, conn=db_connection)["success"]

    deleted = get_money_transfer_agent_by_id(agent_id, conn=db_connection, include_deleted=True)
    assert deleted is not None
    assert deleted["is_deleted"] == 1
    assert deleted["deleted_at"] is not None
    datetime.fromisoformat(deleted["deleted_at"].replace("Z", "+00:00"))
    assert deleted["updated_at"] > original_updated_at

    assert get_money_transfer_agent_by_id(
        agent_id, conn=db_connection, include_deleted=False
    ) is None

    non_existent = delete_money_transfer_agent(str(uuid.uuid4()), conn=db_connection)
    assert not non_existent["success"]
    assert non_existent.get("updated_count", 0) == 0

    already_deleted = delete_money_transfer_agent(agent_id, conn=db_connection)
    assert already_deleted["success"]
    final = get_money_transfer_agent_by_id(agent_id, conn=db_connection, include_deleted=True)
    assert final["is_deleted"] == 1
