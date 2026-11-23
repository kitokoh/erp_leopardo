"""
End-to-end tests for the production-management flow.

Business flow under test (B2B producer account):
    win a project -> capture everything needed -> manage it from the platform

These tests run against a real, migrated SQLite database (Alembic head) so they
exercise the same schema the application uses, unlike the legacy
test_production_module_cruds.py which targets a schema that no longer exists
(project_type column, initialize_database() signature).

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/db/test_production_flow.py -q
"""

import os
import subprocess
import sys
import uuid

import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    """Migrated SQLite database + initialised session manager."""
    db_path = str(tmp_path_factory.mktemp("prodflow") / "test.db")
    env = os.environ.copy()
    env["ALEMBIC_DATABASE_URL"] = f"sqlite:///{db_path}"
    env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=PROJECT_ROOT, env=env, check=True, capture_output=True,
    )

    from app.db.session_manager import session_manager
    session_manager.engine = None
    session_manager.SessionLocal = None
    session_manager.initialize_engine_and_session(db_path)

    session = session_manager.get_session()
    yield session
    session.close()


@pytest.fixture(scope="module")
def seed(db):
    """Minimal reference data: a user, a client, project statuses."""
    from app.models.db.users.user import User
    from app.utils.auth import hash_password
    from app.db.cruds.misc import status_settings_crud
    from app.db.cruds.clients import clients_crud

    user = User(
        user_id=str(uuid.uuid4()), username="prodtest", email="prod@test.com",
        hashed_password=hash_password("x"), full_name="Prod Test", is_active=True,
    )
    db.add(user)
    db.commit()

    status_settings_crud.add_status_setting("Planning", "Project", "#3498db", 1)
    status_settings_crud.add_status_setting("En production", "Project", "#e67e22", 2)

    client = clients_crud.ClientsCRUD().add_client(db, {
        "client_name": "ACME", "project_identifier": "ACM",
        "default_base_folder_path": "/tmp/acm",
        "created_by_user_id": user.user_id,
    })
    assert client.get("success"), client
    return {"user_id": user.user_id, "client_id": client["client_id"]}


def test_full_production_flow(db, seed):
    """win -> capture -> manage -> delete, on the real schema."""
    from app.db.cruds.projects import projects_crud, tasks_crud
    from app.db.cruds.misc import status_settings_crud

    planning = status_settings_crud.get_status_setting_by_name("Planning", "Project")
    assert planning, "Planning status must exist"

    # 1. Win the project / open the production order
    project_id = projects_crud.add_project(db, {
        "project_name": "PO-TEST-1",
        "client_id": seed["client_id"],
        "description": "Batch of 500 units",
        "status_id": planning["status_id"],
        "priority": 2,
    })
    assert project_id, "production order must be created"

    # 2. Capture the production steps, in order
    steps = ["Conception", "Approvisionnement", "Fabrication", "Controle qualite"]
    for name in steps:
        assert tasks_crud.add_task({"project_id": project_id, "task_name": name})

    # 3. Manage it from the platform
    ordered = tasks_crud.get_tasks_by_project_id_ordered_by_sequence(project_id)
    assert [s["task_name"] for s in ordered] == steps, "steps must keep their order"

    assert projects_crud.update_project(db, project_id, {"progress_percentage": 40})
    assert projects_crud.get_project_by_id(db, project_id)["progress_percentage"] == 40

    # 4. Delete cascades to the steps
    assert projects_crud.delete_project_and_tasks(db, project_id)
    assert tasks_crud.get_tasks_by_project_id(project_id) == []


def test_steps_are_isolated_per_order(db, seed):
    """Two orders must not leak steps into each other."""
    from app.db.cruds.projects import projects_crud, tasks_crud

    a = projects_crud.add_project(db, {"project_name": "PO-A", "client_id": seed["client_id"]})
    b = projects_crud.add_project(db, {"project_name": "PO-B", "client_id": seed["client_id"]})
    tasks_crud.add_task({"project_id": a, "task_name": "A-step"})
    tasks_crud.add_task({"project_id": b, "task_name": "B-step"})

    assert [t["task_name"] for t in tasks_crud.get_tasks_by_project_id(a)] == ["A-step"]
    assert [t["task_name"] for t in tasks_crud.get_tasks_by_project_id(b)] == ["B-step"]

    projects_crud.delete_project_and_tasks(db, a)
    projects_crud.delete_project_and_tasks(db, b)


def test_task_dependencies_are_really_persisted(db, seed):
    """
    The task_dependencies table now exists (Alembic b7f1c2d4e5a6). The helpers
    must really persist and read back the edges instead of returning a
    hard-coded success for a dependency that was never stored.
    """
    from app.db.cruds.projects import projects_crud, tasks_crud

    project_id = projects_crud.add_project(
        db, {"project_name": "PO-DEP", "client_id": seed["client_id"]}
    )
    first = tasks_crud.add_task({"project_id": project_id, "task_name": "Step 1"})
    second = tasks_crud.add_task({"project_id": project_id, "task_name": "Step 2"})
    assert first and second

    # Step 2 depends on Step 1
    assert tasks_crud.add_task_dependency(second, first) is True

    predecessors = tasks_crud.get_predecessor_tasks(second)
    assert [p["task_id"] for p in predecessors] == [first]
    assert [p["task_name"] for p in predecessors] == ["Step 1"]

    successors = tasks_crud.get_dependent_tasks(first)
    assert [s["task_id"] for s in successors] == [second]

    # A task cannot depend on itself, and duplicates are rejected
    assert tasks_crud.add_task_dependency(first, first) is False
    assert tasks_crud.add_task_dependency(second, first) is False

    # Removal really deletes the edge
    assert tasks_crud.remove_task_dependency(second, first) is True
    assert tasks_crud.get_predecessor_tasks(second) == []
    assert tasks_crud.remove_task_dependency(second, first) is False

    projects_crud.delete_project_and_tasks(db, project_id)
