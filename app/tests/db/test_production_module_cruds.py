"""
Tests for the production module's CRUD layer: orders (``projects``), steps
(``tasks``) and their dependencies.

The previous version of this file built its own schema and called
``initialize_database()`` with no argument, which now raises
``TypeError: initialize_database() missing 1 required positional argument:
'app_config'``. It also asserted a ``project_type`` column that has never
existed in the schema, and passed ``conn=`` to CRUDs that take a SQLAlchemy
``Session``.

These tests run against a real, migrated SQLite database (Alembic head) and use
the CRUDs with their real signatures:

* ``projects_crud`` / ``tasks_crud`` take a ``Session``;
* ``status_settings_crud`` / ``team_members_crud`` take a raw ``sqlite3``
  connection.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/db/test_production_module_cruds.py -q
"""

import uuid
from datetime import datetime, timedelta

import pytest

from app.db.cruds.misc import status_settings_crud
from app.db.cruds.projects import projects_crud, tasks_crud
from app.db.cruds.users import team_members_crud
from app.tests.db.alembic_db import migrated_db_path, migrated_session, migrated_sqlite  # noqa: F401


def _unique(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


@pytest.fixture()
def db(migrated_db_path):
    """
    A migrated database with the reference data the production flow needs.

    Two handles on the *same* file: a raw ``sqlite3`` connection for the
    cursor-based CRUDs (``status_settings_crud``, ``team_members_crud``,
    ``tasks_crud``) and a SQLAlchemy ``Session`` for ``projects_crud``.
    """
    import sqlite3

    from app.db.session_manager import session_manager

    session_manager.engine = None
    session_manager.SessionLocal = None
    session_manager.initialize_engine_and_session(migrated_db_path)
    session = session_manager.get_session()

    conn = sqlite3.connect(migrated_db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    # Autocommit: the SQLAlchemy Session writes to the same file, and an open
    # write transaction on this connection would block it ("database is
    # locked") for the whole 5 s busy timeout, on every single call.
    conn.isolation_level = None

    for name, status_type in [
        ("Planning", "Project"),
        ("Project In Progress", "Project"),
        ("Project Completed", "Project"),
        ("To Do", "Task"),
        ("Task In Progress", "Task"),
        ("Task Completed", "Task"),
        ("Archived Task", "Task"),
    ]:
        status_settings_crud.add_status_setting(
            status_name=name, status_type=status_type, conn=conn
        )

    # ``add_status_setting`` does not expose the completion/archival flags, so
    # they are set directly — the production service reads them to decide
    # whether a step counts as done.
    conn.execute("UPDATE status_settings SET is_completion_status = 1 "
                 "WHERE status_name IN ('Project Completed', 'Task Completed')")
    conn.execute("UPDATE status_settings SET is_archival_status = 1 "
                 "WHERE status_name = 'Archived Task'")
    conn.commit()

    alice = team_members_crud.add_team_member(
        {"full_name": "Prod Manager Alice", "email": f"alice.{uuid.uuid4().hex[:6]}@example.com",
         "role_or_title": "Production Manager"},
        conn=conn,
    )
    bob = team_members_crud.add_team_member(
        {"full_name": "Worker Bob", "email": f"bob.{uuid.uuid4().hex[:6]}@example.com",
         "role_or_title": "Technician"},
        conn=conn,
    )
    assert alice is not None and bob is not None

    yield session, conn, alice, bob

    conn.close()
    session.close()


def _status_id(conn, name: str, status_type: str) -> int:
    status = status_settings_crud.get_status_setting_by_name(name, status_type, conn=conn)
    assert status is not None, f"status {name!r} ({status_type}) not seeded"
    return status["status_id"]


def _make_order(session, conn, manager_id: int, name: str = None) -> str:
    project_id = projects_crud.add_project(
        session,
        {
            "project_name": name or _unique("PO"),
            "description": "Production order",
            "status_id": _status_id(conn, "Planning", "Project"),
            "manager_team_member_id": manager_id,
            "start_date": datetime.now().strftime("%Y-%m-%d"),
            "deadline_date": (datetime.now() + timedelta(days=30)).strftime("%Y-%m-%d"),
            "priority": 1,
        },
    )
    assert project_id is not None
    return project_id


# --------------------------------------------------------------------------- #
# Production orders (projects)
# --------------------------------------------------------------------------- #
def test_add_production_order(db):
    session, conn, alice, _ = db
    project_id = _make_order(session, conn, alice, name="PO-001")

    order = projects_crud.get_project_by_id(session, project_id)
    assert order is not None
    assert order["project_name"] == "PO-001"
    # The raw sqlite3 connection returns the id as text; the ORM returns an int.
    assert int(order["status_id"]) == _status_id(conn, "Planning", "Project")
    assert int(order["manager_team_member_id"]) == alice


def test_update_production_order(db):
    session, conn, alice, _ = db
    project_id = _make_order(session, conn, alice, name="PO-003")

    in_progress = _status_id(conn, "Project In Progress", "Project")
    assert projects_crud.update_project(
        session,
        project_id,
        {
            "project_name": "PO-003-Updated",
            "description": "Updated description.",
            "status_id": in_progress,
            "priority": 2,
        },
    )

    order = projects_crud.get_project_by_id(session, project_id)
    assert order["project_name"] == "PO-003-Updated"
    assert order["description"] == "Updated description."
    assert order["status_id"] == in_progress
    assert order["priority"] == 2


def test_delete_production_order_cascades_tasks(db):
    session, conn, alice, _ = db
    project_id = _make_order(session, conn, alice, name="PO-004-Cascading")
    todo = _status_id(conn, "To Do", "Task")

    for i in (1, 2):
        tasks_crud.add_task(
            {"project_id": project_id, "task_name": f"Step {i}", "status_id": todo}, conn=conn
        )
    assert len(tasks_crud.get_tasks_by_project_id(project_id, conn=conn)) == 2

    assert projects_crud.delete_project(session, project_id)
    assert projects_crud.get_project_by_id(session, project_id) is None
    assert tasks_crud.get_tasks_by_project_id(project_id, conn=conn) == []


def test_get_all_projects_with_production_filter(db):
    """
    ``get_all_projects`` paginates and returns every project.

    The old test filtered on a ``project_type`` column that does not exist; the
    production/project distinction is carried by the status and by the presence
    of steps, so this checks the listing itself.
    """
    session, conn, alice, _ = db
    first = _make_order(session, conn, alice, name="PO-002")
    second = _make_order(session, conn, alice, name="PO-002-bis")

    all_projects = projects_crud.get_all_projects(session)
    ids = {p["project_id"] for p in all_projects}
    assert {first, second} <= ids


# --------------------------------------------------------------------------- #
# Production steps (tasks)
# --------------------------------------------------------------------------- #
def test_add_production_step(db):
    session, conn, alice, _ = db
    project_id = _make_order(session, conn, alice)

    step_id = tasks_crud.add_task(
        {
            "project_id": project_id,
            "task_name": "Design Widget",
            "description": "Detailed design of the new widget.",
            "status_id": _status_id(conn, "To Do", "Task"),
            "priority": 1,
            "estimated_hours": 10.5,
        },
        conn=conn,
    )
    assert step_id is not None

    step = tasks_crud.get_task_by_id(step_id, conn=conn)
    assert step["task_name"] == "Design Widget"
    assert step["project_id"] == project_id
    assert step["estimated_hours"] == 10.5


def test_get_steps_for_production_order_ordered(db):
    session, conn, alice, _ = db
    project_id = _make_order(session, conn, alice)
    todo = _status_id(conn, "To Do", "Task")

    for name in ("Step Alpha", "Step Beta", "Step Gamma"):
        tasks_crud.add_task(
            {"project_id": project_id, "task_name": name, "status_id": todo}, conn=conn
        )

    steps = tasks_crud.get_tasks_by_project_id_ordered_by_sequence(project_id, conn=conn)
    assert len(steps) == 3
    # Insertion order is preserved when no explicit sequence is given.
    assert [s["task_name"] for s in steps] == ["Step Alpha", "Step Beta", "Step Gamma"]


def test_update_production_step(db):
    session, conn, alice, bob = db
    project_id = _make_order(session, conn, alice)

    step_id = tasks_crud.add_task(
        {"project_id": project_id, "task_name": "Initial Step Name",
         "status_id": _status_id(conn, "To Do", "Task")},
        conn=conn,
    )
    assert step_id is not None

    in_progress = _status_id(conn, "Task In Progress", "Task")
    assert tasks_crud.update_task(
        step_id,
        {
            "task_name": "Updated Step Name",
            "description": "Now with more details.",
            "status_id": in_progress,
            "priority": 2,
            "assignee_team_member_id": bob,
            "due_date": (datetime.now() + timedelta(days=5)).strftime("%Y-%m-%d"),
        },
        conn=conn,
    )

    step = tasks_crud.get_task_by_id(step_id, conn=conn)
    assert step["task_name"] == "Updated Step Name"
    assert step["description"] == "Now with more details."
    assert step["status_id"] == in_progress
    assert step["priority"] == 2
    assert step["assignee_team_member_id"] == bob
    assert step["due_date"] is not None


def test_delete_production_step(db):
    session, conn, alice, _ = db
    project_id = _make_order(session, conn, alice)
    step_id = tasks_crud.add_task(
        {"project_id": project_id, "task_name": "Step To Delete",
         "status_id": _status_id(conn, "To Do", "Task")},
        conn=conn,
    )
    assert step_id is not None

    assert tasks_crud.delete_task(step_id, conn=conn)
    assert tasks_crud.get_task_by_id(step_id, conn=conn) is None


def test_task_dependencies_for_steps(db):
    session, conn, alice, _ = db
    project_id = _make_order(session, conn, alice)
    todo = _status_id(conn, "To Do", "Task")

    first = tasks_crud.add_task(
        {"project_id": project_id, "task_name": "Predecessor Step", "status_id": todo}, conn=conn
    )
    second = tasks_crud.add_task(
        {"project_id": project_id, "task_name": "Successor Step", "status_id": todo}, conn=conn
    )
    assert first is not None and second is not None

    assert tasks_crud.add_task_dependency(second, first, conn=conn)

    predecessors = tasks_crud.get_predecessor_tasks(second, conn=conn)
    assert len(predecessors) == 1
    assert predecessors[0]["task_id"] == first

    dependents = tasks_crud.get_dependent_tasks(first, conn=conn)
    assert len(dependents) == 1
    assert dependents[0]["task_id"] == second

    assert tasks_crud.remove_task_dependency(second, first, conn=conn)
    assert tasks_crud.get_predecessor_tasks(second, conn=conn) == []


def test_get_tasks_by_assignee_id_for_steps(db):
    session, conn, alice, bob = db
    project_id = _make_order(session, conn, alice)

    active = tasks_crud.add_task(
        {"project_id": project_id, "task_name": "Bobs Active Step",
         "assignee_team_member_id": bob, "status_id": _status_id(conn, "To Do", "Task")},
        conn=conn,
    )
    tasks_crud.add_task(
        {"project_id": project_id, "task_name": "Bobs Completed Step",
         "assignee_team_member_id": bob,
         "status_id": _status_id(conn, "Task Completed", "Task")},
        conn=conn,
    )

    all_tasks = tasks_crud.get_tasks_by_assignee_id(bob, conn=conn)
    assert len(all_tasks) == 2
    assert active in {t["task_id"] for t in all_tasks}
