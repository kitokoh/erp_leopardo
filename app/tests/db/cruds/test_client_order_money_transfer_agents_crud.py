"""
Tests for ``app/db/cruds/clients/client_order_money_transfer_agents_crud.py``.

These were written against an API and a schema that no longer exist: they
called ``add_role("admin", conn=conn)``, ``add_client(data, conn=conn)``,
``add_project(data, conn=conn)`` and ``add_money_transfer_agent(data,
conn=conn)``, and they queried ``ClientOrder_MoneyTransferAgents`` with
PascalCase columns (``assignment_id``, ``agent_id``, ``email_status``) that the
migrations never create.

They now run against a real, migrated SQLite database (Alembic head) and the
real signatures. The CRUD itself was rewritten on SQLAlchemy in the same round:
it used to write six columns the table did not have, so every assignment
silently failed.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest \
        app/tests/db/cruds/test_client_order_money_transfer_agents_crud.py -q
"""

import uuid

import pytest

from app.db.cruds.clients.client_order_money_transfer_agents_crud import (
    assign_agent_to_client_order,
    get_assigned_agents_for_client,
    get_assigned_agents_for_client_order,
    unassign_agent_from_client_order,
    update_assignment_details,
)
from app.db.cruds.misc.money_transfer_agents_crud import money_transfer_agents_crud  # noqa: F401 - parity with the GUI call sites
from app.db.cruds.users import roles_crud
from app.db.cruds.users.users_crud import add_user
from app.models.db.clients.client import Client
from app.models.db.locations.city import City
from app.models.db.locations.country import Country
from app.models.db.misc.moneytransferagents import MoneyTransferAgent
from app.models.db.projects.project import Project
from app.tests.db.alembic_db import migrated_session  # noqa: F401 - fixture


def _unique(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def _prerequisites(session, client_name=None, project_name=None, agent_name=None):
    """
    Creates the rows the assignment needs, through the real CRUDs.

    ``client_order_money_transfer_agents`` has foreign keys on ``clients`` and
    ``money_transfer_agents``, and the fixture turns ``PRAGMA foreign_keys`` on,
    so a dangling reference fails here instead of passing silently.
    """
    role = roles_crud.add_role(session, _unique("Role"), "Role for the COMA tests")
    user = add_user(
        session,
        username=_unique("coma_user"),
        password="password",
        role_id=role.role_id,
        full_name="COMA Test User",
        email=f"{_unique('coma')}@example.com",
    )
    assert user is not None

    client = Client(
        client_id=str(uuid.uuid4()),
        client_name=client_name or _unique("Client COMA"),
        project_identifier=_unique("proj"),
        created_by_user_id=user,
    )
    session.add(client)

    project = Project(
        project_id=str(uuid.uuid4()),
        client_id=client.client_id,
        project_name=project_name or _unique("Project COMA"),
    )
    session.add(project)

    country = Country(country_name=_unique("Testland"))
    session.add(country)
    session.flush()

    city = City(city_name=_unique("Testville"), country_id=country.country_id)
    session.add(city)
    session.commit()

    agent = MoneyTransferAgent(
        agent_id=str(uuid.uuid4()),
        name=agent_name or _unique("Agent COMA"),
        agent_type="Bank",
        country_id=country.country_id,
        city_id=city.city_id,
    )
    session.add(agent)
    session.commit()

    return {
        "client_id": client.client_id,
        "project_id": project.project_id,
        "agent_id": agent.agent_id,
        "user_id": user,
    }


def test_assign_agent_to_client_order_success(migrated_session):
    prereqs = _prerequisites(migrated_session)
    details = "Urgent transfer for project phase 1"

    result = assign_agent_to_client_order(
        client_id=prereqs["client_id"],
        order_id=prereqs["project_id"],
        agent_id=prereqs["agent_id"],
        assignment_details=details,
        fee_estimate=150.75,
        db=migrated_session,
    )

    assert result["success"], result
    assignment_id = result["assignment_id"]

    from app.models.db.clients.clientorder_moneytransferagents import (
        ClientOrderMoneyTransferAgent,
    )

    row = migrated_session.get(ClientOrderMoneyTransferAgent, assignment_id)
    assert row is not None
    assert row.client_id == prereqs["client_id"]
    assert row.order_id == prereqs["project_id"]
    assert row.money_transfer_agent_id == prereqs["agent_id"]
    assert row.assignment_details == details
    assert row.fee_estimate == pytest.approx(150.75)
    assert row.email_status == "Pending"
    assert row.is_deleted is False
    assert row.assigned_at is not None
    assert row.updated_at is not None


def test_assign_agent_to_client_order_invalid_fk(migrated_session):
    prereqs = _prerequisites(migrated_session)

    result = assign_agent_to_client_order(
        client_id=prereqs["client_id"],
        order_id=prereqs["project_id"],
        agent_id=str(uuid.uuid4()),  # no such agent
        db=migrated_session,
    )

    assert not result["success"]
    assert "integrity error" in result.get("error", "").lower()


def test_assign_agent_to_client_order_missing_arguments(migrated_session):
    result = assign_agent_to_client_order(
        client_id="", order_id="x", agent_id="y", db=migrated_session
    )
    assert not result["success"]
    assert "required" in result["error"].lower()


def test_get_assigned_agents_for_client_order(migrated_session):
    agent_name = _unique("AgentForOrderTest")
    prereqs = _prerequisites(migrated_session, agent_name=agent_name)
    assign_agent_to_client_order(
        client_id=prereqs["client_id"],
        order_id=prereqs["project_id"],
        agent_id=prereqs["agent_id"],
        db=migrated_session,
    )

    assignments = get_assigned_agents_for_client_order(
        client_id=prereqs["client_id"],
        order_id=prereqs["project_id"],
        db=migrated_session,
    )
    assert len(assignments) == 1
    assignment = assignments[0]
    assert assignment["agent_id"] == prereqs["agent_id"]
    assert assignment["agent_name"] == agent_name  # joined
    assert assignment["project_name"] is not None  # joined

    # An unknown order yields nothing rather than raising.
    assert get_assigned_agents_for_client_order(
        client_id=prereqs["client_id"], order_id=str(uuid.uuid4()), db=migrated_session
    ) == []


def test_get_assigned_agents_for_client(migrated_session):
    agent_name = _unique("AgentForClientTest")
    prereqs = _prerequisites(migrated_session, agent_name=agent_name)

    second_project = Project(
        project_id=str(uuid.uuid4()),
        client_id=prereqs["client_id"],
        project_name=_unique("Other Project COMA"),
    )
    migrated_session.add(second_project)
    migrated_session.commit()

    for order_id in (prereqs["project_id"], second_project.project_id):
        assign_agent_to_client_order(
            client_id=prereqs["client_id"],
            order_id=order_id,
            agent_id=prereqs["agent_id"],
            db=migrated_session,
        )

    client_assignments = get_assigned_agents_for_client(
        client_id=prereqs["client_id"], db=migrated_session
    )
    assert len(client_assignments) == 2
    assert {row["agent_name"] for row in client_assignments} == {agent_name}


def test_update_assignment_details(migrated_session):
    prereqs = _prerequisites(migrated_session)
    assignment_id = assign_agent_to_client_order(
        client_id=prereqs["client_id"],
        order_id=prereqs["project_id"],
        agent_id=prereqs["agent_id"],
        db=migrated_session,
    )["assignment_id"]

    result = update_assignment_details(
        assignment_id, details="Updated note", fee=99.5, email_status="Sent", db=migrated_session
    )
    assert result["success"], result

    row = get_assigned_agents_for_client_order(
        client_id=prereqs["client_id"], order_id=prereqs["project_id"], db=migrated_session
    )[0]
    assert row["assignment_details"] == "Updated note"
    assert row["fee_estimate"] == pytest.approx(99.5)
    assert row["email_status"] == "Sent"

    # An unknown status is refused before touching the row.
    assert not update_assignment_details(
        assignment_id, email_status="Bogus", db=migrated_session
    )["success"]


def test_unassign_agent_from_client_order(migrated_session):
    prereqs = _prerequisites(migrated_session)
    assignment_id = assign_agent_to_client_order(
        client_id=prereqs["client_id"],
        order_id=prereqs["project_id"],
        agent_id=prereqs["agent_id"],
        db=migrated_session,
    )["assignment_id"]

    assert unassign_agent_from_client_order(assignment_id, db=migrated_session)["success"]

    from app.models.db.clients.clientorder_moneytransferagents import (
        ClientOrderMoneyTransferAgent,
    )

    row = migrated_session.get(ClientOrderMoneyTransferAgent, assignment_id)
    migrated_session.refresh(row)
    assert row.is_deleted is True
    assert row.deleted_at is not None

    # Soft-deleted rows disappear from the default listing...
    assert get_assigned_agents_for_client_order(
        client_id=prereqs["client_id"], order_id=prereqs["project_id"], db=migrated_session
    ) == []
    # ...but stay available for audit.
    assert len(get_assigned_agents_for_client_order(
        client_id=prereqs["client_id"],
        order_id=prereqs["project_id"],
        db=migrated_session,
        include_deleted=True,
    )) == 1

    # Unassigning twice is refused, not silently accepted.
    assert not unassign_agent_from_client_order(assignment_id, db=migrated_session)["success"]
