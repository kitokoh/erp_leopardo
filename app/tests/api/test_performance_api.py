"""
HTTP tests for the performance module (goals).

These were previously uncollectable: the module imported ``client``,
``db_session`` and ``get_auth_token`` from ``app.tests.api.test_auth_api``, but
that module only defines ``get_auth_token`` — the two fixtures never existed, so
pytest aborted the whole run at collection time.

They are now self-contained: they build their own migrated database, seed the
roles/users/employees the endpoints need, and drive the real app through
``TestClient`` with real JWTs.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/api/test_performance_api.py -q
"""

import os
import subprocess
import sys
import uuid
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))

# Roles the performance endpoints check by name.
TEST_USERS = {
    "admin": {"username": "perf_admin", "role": "admin"},
    "hr": {"username": "perf_hr", "role": "hr_manager"},
    "manager": {"username": "perf_manager", "role": "manager"},
    "employee": {"username": "perf_emp1", "role": "employee"},
    "employee2": {"username": "perf_emp2", "role": "employee"},
}
PASSWORD = "password"


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    """A migrated SQLite database with the shared session manager bound to it."""
    db_path = str(tmp_path_factory.mktemp("perfapi") / "test.db")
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
def seeded(db):
    """
    Seeds the roles, the users and the employees the endpoints need.

    Returns ``{'users': {key: user_id}, 'employees': {key: employee_id}}``.
    """
    from app.db.cruds.users import roles_crud, users_crud
    from app.models.db.employees.employee import Employee
    from app.models.db.users.user import User
    from app.utils.auth import hash_password

    user_ids = {}
    employee_ids = {}

    for key, spec in TEST_USERS.items():
        role = roles_crud.get_role_by_name(db, spec["role"])
        if not role:
            role = roles_crud.add_role(db, spec["role"], f"{spec['role']} role")

        user = users_crud.get_user_by_username(db, spec["username"])
        if not user:
            user = User(
                user_id=str(uuid.uuid4()),
                username=spec["username"],
                email=f"{spec['username']}@example.com",
                hashed_password=hash_password(PASSWORD),
                full_name=f"User {key}",
                is_active=True,
                role_id=role.role_id,
            )
            db.add(user)
            db.commit()
        user_ids[key] = user.user_id

        # The goals endpoints validate employee_id against the employees table.
        employee = db.query(Employee).filter(Employee.email == f"{spec['username']}@example.com").first()
        if not employee:
            employee = Employee(
                id=str(uuid.uuid4()),
                first_name=key.capitalize(),
                last_name="Perf",
                email=f"{spec['username']}@example.com",
                start_date=datetime(2024, 1, 1),
                is_active=True,
            )
            db.add(employee)
            db.commit()
        employee_ids[key] = employee.id

    return {"users": user_ids, "employees": employee_ids}


@pytest.fixture(scope="module")
def client(db, seeded):
    """A TestClient bound to the migrated database."""
    from app.api.main import app
    from app.db.session_manager import get_db as get_db_dependency

    def _override_get_db():
        session = db
        try:
            yield session
        finally:
            pass  # the module-scoped fixture owns the session

    app.dependency_overrides[get_db_dependency] = _override_get_db

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()


def _token(client, key: str) -> str:
    """Logs in through the real endpoint and returns the bearer token."""
    response = client.post(
        "/api/auth/token",
        data={"username": TEST_USERS[key]["username"], "password": PASSWORD},
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _auth(client, key: str) -> dict:
    return {"Authorization": f"Bearer {_token(client, key)}"}


# --------------------------------------------------------------------------- #
# Goals
# --------------------------------------------------------------------------- #
def test_manager_creates_a_goal_for_an_employee(client, seeded):
    response = client.post(
        "/performance/goals/",
        headers=_auth(client, "manager"),
        json={
            "employee_id": seeded["employees"]["employee"],
            "title": "New Goal for Emp1",
            "set_by_id": seeded["users"]["manager"],
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["employee_id"] == seeded["employees"]["employee"]
    assert body["set_by_id"] == seeded["users"]["manager"]


def test_employee_creates_a_goal_for_themselves(client, seeded):
    response = client.post(
        "/performance/goals/",
        headers=_auth(client, "employee"),
        json={
            "employee_id": seeded["employees"]["employee"],
            "title": "My Own Goal",
            "set_by_id": seeded["users"]["employee"],
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["set_by_id"] == seeded["users"]["employee"]


def test_goal_for_an_unknown_employee_is_404(client, seeded):
    response = client.post(
        "/performance/goals/",
        headers=_auth(client, "manager"),
        json={
            "employee_id": "ghost-emp",
            "title": "Ghost Goal",
            "set_by_id": seeded["users"]["manager"],
        },
    )
    assert response.status_code == 404, response.text


def test_employee_cannot_set_a_goal_for_someone_else(client, seeded):
    response = client.post(
        "/performance/goals/",
        headers=_auth(client, "employee"),
        json={
            "employee_id": seeded["employees"]["employee2"],
            "title": "Unauthorized Goal",
            "set_by_id": seeded["users"]["employee"],
        },
    )
    assert response.status_code == 403, response.text


def test_goals_require_authentication(client, seeded):
    response = client.post(
        "/performance/goals/",
        json={"employee_id": seeded["employees"]["employee"], "title": "No token"},
    )
    assert response.status_code == 401, response.text
