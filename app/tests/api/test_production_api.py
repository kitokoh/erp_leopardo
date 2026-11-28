"""
HTTP integration tests for the production module.

These drive the real FastAPI app through ``TestClient`` against a real,
Alembic-migrated SQLite database, so they exercise the whole stack: routing,
authentication dependency, Pydantic validation, the service layer, the CRUD
layer and the schema.

They complement ``test_production_flow.py`` (which tests the CRUD/service layer
directly) by covering what only the HTTP surface can break: route names, status
codes, error mapping, and the nested-order validation.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/api/test_production_api.py -q
"""

import os
import subprocess
import sys
import uuid

import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))

# Role the authenticated test user currently has. Mutated by the `as_role`
# fixture so the permission tests can exercise a refused role and then restore
# the default one.
_CURRENT_ROLE = {"value": "Administrator"}


@pytest.fixture()
def as_role():
    """Impersonate a role for the duration of one test, then restore it."""
    previous = _CURRENT_ROLE["value"]

    def _set(role: str) -> None:
        _CURRENT_ROLE["value"] = role

    yield _set
    _CURRENT_ROLE["value"] = previous


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    """A TestClient bound to a freshly migrated database and a seeded user."""
    db_path = str(tmp_path_factory.mktemp("prodapi") / "test.db")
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

    # Seed: statuses (the API lifespan does this in production), a user, a client.
    from app.db.seeders.production_status_seeder import seed_production_statuses
    from app.models.db.users.user import User
    from app.utils.auth import hash_password
    from app.db.cruds.clients import clients_crud

    session = session_manager.get_session()
    try:
        seed_production_statuses(db=session)

        user = User(
            user_id=str(uuid.uuid4()), username="prodapi", email="prodapi@test.com",
            hashed_password=hash_password("x"), full_name="Prod API", is_active=True,
        )
        session.add(user)
        session.commit()

        created = clients_crud.ClientsCRUD().add_client(session, {
            "client_name": "ACME API", "project_identifier": "ACMA",
            "default_base_folder_path": "/tmp/acma",
            "created_by_user_id": user.user_id,
        })
        assert created.get("success"), created
        client_id = created["client_id"]
        # Read the id while the instance is still bound: after close() the
        # object is detached and any attribute access raises
        # DetachedInstanceError.
        user_id = user.user_id
    finally:
        session.close()

    from app.api.main import app
    from app.api.auth import get_current_active_user
    from app.api.models import UserInDB
    from app.db.session_manager import get_db as get_db_dependency

    async def _override_user():
        # The role is read from a mutable holder so the permission tests can
        # impersonate a read-only account without rebuilding the whole fixture.
        return UserInDB(
            username="prodapi", email="prodapi@test.com", full_name="Prod API",
            role=_CURRENT_ROLE["value"], is_active=True, user_id=user_id,
        )

    def _override_get_db():
        """
        Bind the API to THIS test database.

        The repository-level ``conftest.py`` installs a global override of
        ``get_db`` pointing at its own database, and it also initialises the
        shared engine. Without re-overriding here, every request would hit that
        other database and the seeded statuses/client would be invisible.
        """
        db = session_manager.get_session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_current_active_user] = _override_user
    app.dependency_overrides[get_db_dependency] = _override_get_db

    # The cursor-based CRUD layer (tasks, milestones, KPIs, activity log) does
    # not go through get_db: it opens a raw sqlite3 connection from the module
    # level config. Point that at the same file.
    import app.db.connection as _connection
    _connection._db_config = {"database_type": "sqlite", "database_path": db_path}

    with TestClient(app) as test_client:
        test_client.client_id = client_id  # type: ignore[attr-defined]
        yield test_client

    app.dependency_overrides.clear()


# --------------------------------------------------------------------------- #
# Reference data
# --------------------------------------------------------------------------- #
def test_statuses_are_seeded_and_listed(client):
    for status_type in ("Project", "Task"):
        response = client.get("/api/production/statuses", params={"status_type": status_type})
        assert response.status_code == 200, response.text
        names = [s["status_name"] for s in response.json()["statuses"]]
        assert names, f"no {status_type} statuses seeded"

    assert "Planning" in [
        s["status_name"] for s in
        client.get("/api/production/statuses", params={"status_type": "Project"}).json()["statuses"]
    ]


def test_unknown_status_type_is_rejected(client):
    response = client.get("/api/production/statuses", params={"status_type": "Nope"})
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_status_type"


# --------------------------------------------------------------------------- #
# The full business flow over HTTP
# --------------------------------------------------------------------------- #
def test_full_flow_over_http(client):
    """
    win a project -> capture everything -> manage it -> delete it
    """
    client_id = client.client_id

    # 1. Win the project: capture the order and its ordered steps in one call.
    payload = {
        "project_name": "PO-HTTP-1",
        "client_id": client_id,
        "description": "Batch of 500 units",
        "start_date": "2026-12-01",
        "deadline_date": "2026-12-20",
        "budget": 25000.0,
        "priority": 2,
        "steps": ["Conception", "Approvisionnement", "Fabrication", "Controle qualite"],
    }
    response = client.post("/api/production/orders", json=payload)
    assert response.status_code == 201, response.text
    created = response.json()
    order_id = created["project_id"]
    assert created["status_id"] is not None, "order must get a default status"
    assert len(created["steps"]) == 4

    # 2. Read it back: steps keep their order and carry their dependency state.
    response = client.get(f"/api/production/orders/{order_id}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert [s["task_name"] for s in body["steps"]] == payload["steps"]
    assert all(s["is_blocked"] is False for s in body["steps"])
    assert body["order"]["progress_percentage"] == 0

    step_ids = [s["task_id"] for s in body["steps"]]

    # 3. Manage it: declare that Fabrication waits for Approvisionnement.
    response = client.post(
        f"/api/production/orders/{order_id}/steps/{step_ids[2]}/dependencies",
        json={"depends_on_task_id": step_ids[1]},
    )
    assert response.status_code == 201, response.text

    # The dependent step is now blocked, the predecessor is not.
    steps = client.get(f"/api/production/orders/{order_id}/steps").json()["steps"]
    by_id = {s["task_id"]: s for s in steps}
    assert by_id[step_ids[2]]["is_blocked"] is True
    assert by_id[step_ids[1]]["is_blocked"] is False

    # 4. A blocked step cannot be completed.
    response = client.patch(
        f"/api/production/orders/{order_id}/steps/{step_ids[2]}",
        json={"status": "Termine"},
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "step_blocked"

    # 5. Completing the predecessor unblocks it, and progress is derived.
    response = client.patch(
        f"/api/production/orders/{order_id}/steps/{step_ids[1]}",
        json={"status": "Termine"},
    )
    assert response.status_code == 200, response.text

    summary = client.get(f"/api/production/orders/{order_id}/summary").json()
    assert summary["completed_step_count"] == 1
    assert summary["step_count"] == 4
    assert summary["progress_percentage"] == 25, summary

    response = client.patch(
        f"/api/production/orders/{order_id}/steps/{step_ids[2]}",
        json={"status": "Termine"},
    )
    assert response.status_code == 200, response.text
    assert client.get(f"/api/production/orders/{order_id}/summary").json()["progress_percentage"] == 50

    # 6. Add a step after the fact.
    response = client.post(
        f"/api/production/orders/{order_id}/steps",
        json={"task_name": "Emballage", "estimated_hours": 4},
    )
    assert response.status_code == 201, response.text
    assert client.get(f"/api/production/orders/{order_id}/summary").json()["step_count"] == 5

    # 7. The audit trail recorded the mutations.
    events = client.get(f"/api/production/orders/{order_id}/events").json()["events"]
    actions = {e["action_type"] for e in events}
    assert "production.order_created" in actions
    assert "production.step_updated" in actions
    assert "production.dependency_added" in actions

    # 8. Delete cascades to the steps.
    assert client.delete(f"/api/production/orders/{order_id}").status_code == 200
    assert client.get(f"/api/production/orders/{order_id}").status_code == 404


# --------------------------------------------------------------------------- #
# Validation rules
# --------------------------------------------------------------------------- #
def test_order_requires_a_known_client(client):
    response = client.post("/api/production/orders", json={
        "project_name": "PO-BAD-CLIENT", "client_id": "does-not-exist",
    })
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "unknown_client"


def test_order_rejects_inverted_dates(client):
    response = client.post("/api/production/orders", json={
        "project_name": "PO-BAD-DATES", "client_id": client.client_id,
        "start_date": "2026-12-20", "deadline_date": "2026-12-01",
    })
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_date_range"


def test_order_rejects_duplicate_step_names(client):
    response = client.post("/api/production/orders", json={
        "project_name": "PO-DUP", "client_id": client.client_id,
        "steps": ["Fabrication", "fabrication"],
    })
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "duplicate_step"


def test_unknown_status_name_is_rejected(client):
    response = client.post("/api/production/orders", json={
        "project_name": "PO-BAD-STATUS", "client_id": client.client_id,
        "status": "Statut Inexistant",
    })
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "unknown_status"


def test_missing_order_returns_404(client):
    response = client.get("/api/production/orders/00000000-0000-0000-0000-000000000000")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "order_not_found"


# --------------------------------------------------------------------------- #
# Dependency graph rules
# --------------------------------------------------------------------------- #
def _make_order(client, name, steps):
    response = client.post("/api/production/orders", json={
        "project_name": name, "client_id": client.client_id, "steps": steps,
    })
    assert response.status_code == 201, response.text
    body = response.json()
    return body["project_id"], [s["task_id"] for s in body["steps"]]


def test_dependency_cycle_is_rejected(client):
    order_id, ids = _make_order(client, "PO-CYCLE", ["A", "B", "C"])

    assert client.post(
        f"/api/production/orders/{order_id}/steps/{ids[1]}/dependencies",
        json={"depends_on_task_id": ids[0]},
    ).status_code == 201
    assert client.post(
        f"/api/production/orders/{order_id}/steps/{ids[2]}/dependencies",
        json={"depends_on_task_id": ids[1]},
    ).status_code == 201

    # C -> A would close the loop A -> B -> C -> A
    response = client.post(
        f"/api/production/orders/{order_id}/steps/{ids[0]}/dependencies",
        json={"depends_on_task_id": ids[2]},
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "dependency_cycle"

    client.delete(f"/api/production/orders/{order_id}")


def test_self_dependency_is_rejected(client):
    order_id, ids = _make_order(client, "PO-SELF", ["A"])
    response = client.post(
        f"/api/production/orders/{order_id}/steps/{ids[0]}/dependencies",
        json={"depends_on_task_id": ids[0]},
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "self_dependency"
    client.delete(f"/api/production/orders/{order_id}")


def test_duplicate_dependency_is_rejected(client):
    order_id, ids = _make_order(client, "PO-DUPDEP", ["A", "B"])
    url = f"/api/production/orders/{order_id}/steps/{ids[1]}/dependencies"
    assert client.post(url, json={"depends_on_task_id": ids[0]}).status_code == 201
    response = client.post(url, json={"depends_on_task_id": ids[0]})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "duplicate_dependency"
    client.delete(f"/api/production/orders/{order_id}")


def test_dependency_across_orders_is_rejected(client):
    order_a, ids_a = _make_order(client, "PO-XA", ["A1"])
    order_b, ids_b = _make_order(client, "PO-XB", ["B1"])

    response = client.post(
        f"/api/production/orders/{order_a}/steps/{ids_a[0]}/dependencies",
        json={"depends_on_task_id": ids_b[0]},
    )
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "step_not_found"

    client.delete(f"/api/production/orders/{order_a}")
    client.delete(f"/api/production/orders/{order_b}")


def test_dependency_can_be_removed(client):
    order_id, ids = _make_order(client, "PO-RMDEP", ["A", "B"])
    url = f"/api/production/orders/{order_id}/steps/{ids[1]}/dependencies"
    assert client.post(url, json={"depends_on_task_id": ids[0]}).status_code == 201

    graph = client.get(f"/api/production/orders/{order_id}/dependencies").json()
    assert graph["edge_count"] == 1

    assert client.delete(f"{url}/{ids[0]}").status_code == 200
    assert client.get(f"/api/production/orders/{order_id}/dependencies").json()["edge_count"] == 0

    # Removing it twice is a 404, not a silent success.
    assert client.delete(f"{url}/{ids[0]}").status_code == 404
    client.delete(f"/api/production/orders/{order_id}")


def test_dependencies_declared_at_creation(client):
    """A step may reference its predecessors by index in the `steps` list."""
    response = client.post("/api/production/orders", json={
        "project_name": "PO-DECLARED", "client_id": client.client_id,
        "steps": [
            {"task_name": "S1"},
            {"task_name": "S2", "depends_on_task_ids": [0]},
        ],
    })
    assert response.status_code == 201, response.text
    order_id = response.json()["project_id"]

    graph = client.get(f"/api/production/orders/{order_id}/dependencies").json()
    assert graph["edge_count"] == 1, graph
    client.delete(f"/api/production/orders/{order_id}")


# --------------------------------------------------------------------------- #
# Nested-route safety
# --------------------------------------------------------------------------- #
def test_step_of_another_order_cannot_be_patched(client):
    order_a, ids_a = _make_order(client, "PO-NA", ["A1"])
    order_b, _ = _make_order(client, "PO-NB", ["B1"])

    response = client.patch(
        f"/api/production/orders/{order_b}/steps/{ids_a[0]}",
        json={"task_name": "hijacked"},
    )
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "step_not_found"

    client.delete(f"/api/production/orders/{order_a}")
    client.delete(f"/api/production/orders/{order_b}")


def test_legacy_flat_route_still_works(client):
    """The deprecated flat route must keep working for existing clients."""
    order_id, ids = _make_order(client, "PO-LEGACY", ["A"])
    response = client.patch(f"/api/production/steps/{ids[0]}", json={"task_name": "A renamed"})
    assert response.status_code == 200, response.text
    client.delete(f"/api/production/orders/{order_id}")


# --------------------------------------------------------------------------- #
# Milestones and KPIs
# --------------------------------------------------------------------------- #
def test_milestones_crud(client):
    order_id, _ = _make_order(client, "PO-MILESTONE", ["A"])

    response = client.post(f"/api/production/orders/{order_id}/milestones", json={
        "milestone_name": "Livraison client", "due_date": "2026-12-15",
    })
    assert response.status_code == 201, response.text
    milestone_id = response.json()["milestone_id"]

    listed = client.get(f"/api/production/orders/{order_id}/milestones").json()["milestones"]
    assert [m["milestone_name"] for m in listed] == ["Livraison client"]

    response = client.patch(
        f"/api/production/orders/{order_id}/milestones/{milestone_id}",
        json={"milestone_name": "Livraison finale"},
    )
    assert response.status_code == 200, response.text
    listed = client.get(f"/api/production/orders/{order_id}/milestones").json()["milestones"]
    assert listed[0]["milestone_name"] == "Livraison finale"

    assert client.delete(
        f"/api/production/orders/{order_id}/milestones/{milestone_id}"
    ).status_code == 200
    assert client.get(f"/api/production/orders/{order_id}/milestones").json()["milestones"] == []

    client.delete(f"/api/production/orders/{order_id}")


def test_kpis_crud(client):
    order_id, _ = _make_order(client, "PO-KPI", ["A"])

    response = client.post(f"/api/production/orders/{order_id}/kpis", json={
        "name": "Taux de rebut", "value": 2.5, "target": 1.0, "unit": "%",
    })
    assert response.status_code == 201, response.text
    kpi_id = response.json()["kpi_id"]

    listed = client.get(f"/api/production/orders/{order_id}/kpis").json()["kpis"]
    assert len(listed) == 1
    assert listed[0]["name"] == "Taux de rebut"
    assert listed[0]["value"] == 2.5

    response = client.patch(
        f"/api/production/orders/{order_id}/kpis/{kpi_id}", json={"value": 1.8},
    )
    assert response.status_code == 200, response.text
    assert client.get(f"/api/production/orders/{order_id}/kpis").json()["kpis"][0]["value"] == 1.8

    assert client.delete(f"/api/production/orders/{order_id}/kpis/{kpi_id}").status_code == 200
    assert client.get(f"/api/production/orders/{order_id}/kpis").json()["kpis"] == []

    client.delete(f"/api/production/orders/{order_id}")


# --------------------------------------------------------------------------- #
# Listing and timeline
# --------------------------------------------------------------------------- #
def test_list_orders_filters(client):
    order_id, _ = _make_order(client, "PO-FILTER-UNIQUE", ["A"])

    by_search = client.get("/api/production/orders", params={"search": "FILTER-UNIQUE"}).json()
    assert [o["project_id"] for o in by_search["orders"]] == [order_id]

    by_client = client.get("/api/production/orders",
                           params={"client_id": client.client_id}).json()
    assert order_id in [o["project_id"] for o in by_client["orders"]]

    client.delete(f"/api/production/orders/{order_id}")


def test_timeline_reports_positions_and_blocking(client):
    order_id, ids = _make_order(client, "PO-TIMELINE", ["A", "B"])
    client.post(f"/api/production/orders/{order_id}/steps/{ids[1]}/dependencies",
                json={"depends_on_task_id": ids[0]})

    timeline = client.get(f"/api/production/orders/{order_id}/timeline").json()["timeline"]
    assert [t["position"] for t in timeline] == [1, 2]
    assert timeline[0]["is_blocked"] is False
    assert timeline[1]["is_blocked"] is True
    assert timeline[1]["depends_on"][0]["task_id"] == ids[0]

    client.delete(f"/api/production/orders/{order_id}")


# --------------------------------------------------------------------------- #
# Role-based permissions
# --------------------------------------------------------------------------- #
def test_read_only_role_cannot_create_an_order(client, as_role):
    """A read-only account must not be able to win a project."""
    as_role("read_only_user")
    response = client.post("/api/production/orders", json={
        "project_name": "PO-FORBIDDEN", "client_id": client.client_id,
    })
    assert response.status_code == 403, response.text
    assert response.json()["detail"]["code"] == "production_write_forbidden"


def test_standard_user_cannot_mutate_but_can_read(client, as_role):
    """standard_user reads production but does not write it."""
    order_id, ids = _make_order(client, "PO-STD", ["A"])

    as_role("standard_user")
    # Read is allowed.
    assert client.get(f"/api/production/orders/{order_id}").status_code == 200
    assert client.get("/api/production/orders").status_code == 200

    # Every mutation is refused.
    assert client.patch(f"/api/production/orders/{order_id}",
                        json={"project_name": "nope"}).status_code == 403
    assert client.delete(f"/api/production/orders/{order_id}").status_code == 403
    assert client.post(f"/api/production/orders/{order_id}/steps",
                       json={"task_name": "nope"}).status_code == 403
    assert client.patch(f"/api/production/orders/{order_id}/steps/{ids[0]}",
                        json={"task_name": "nope"}).status_code == 403
    assert client.delete(f"/api/production/orders/{order_id}/steps/{ids[0]}").status_code == 403
    assert client.post(f"/api/production/orders/{order_id}/milestones",
                       json={"milestone_name": "nope", "due_date": "2026-12-01"}).status_code == 403
    assert client.post(f"/api/production/orders/{order_id}/kpis",
                       json={"name": "nope"}).status_code == 403

    # The order is untouched.
    assert client.get(f"/api/production/orders/{order_id}").json()["order"]["project_name"] == "PO-STD"
    client.delete(f"/api/production/orders/{order_id}")


def test_operator_role_can_run_production(client, as_role):
    """Operator is the shop-floor role: it must be able to write."""
    as_role("Operator")
    order_id, ids = _make_order(client, "PO-OPERATOR", ["A", "B"])

    assert client.post(f"/api/production/orders/{order_id}/steps/{ids[1]}/dependencies",
                       json={"depends_on_task_id": ids[0]}).status_code == 201
    assert client.patch(f"/api/production/orders/{order_id}/steps/{ids[0]}",
                        json={"status": "Termine"}).status_code == 200
    assert client.patch(f"/api/production/orders/{order_id}",
                        json={"project_name": "PO-OPERATOR-2"}).status_code == 200
    assert client.delete(f"/api/production/orders/{order_id}").status_code == 200


def test_unknown_role_is_refused_on_read(client, as_role):
    """An unknown role is refused rather than silently allowed."""
    as_role("some_unseeded_role")
    assert client.get("/api/production/orders").status_code == 403
    assert client.get("/api/production/statuses").status_code == 403


def test_legacy_flat_route_is_also_permission_checked(client, as_role):
    """The deprecated route must not be a permission bypass."""
    order_id, ids = _make_order(client, "PO-LEGACY-PERM", ["A"])
    as_role("read_only_user")
    assert client.patch(f"/api/production/steps/{ids[0]}",
                        json={"task_name": "nope"}).status_code == 403
    as_role("Administrator")
    client.delete(f"/api/production/orders/{order_id}")


# --------------------------------------------------------------------------- #
# SQL pagination and filters
# --------------------------------------------------------------------------- #
def test_list_orders_pagination_is_sql_backed(client):
    """
    The listing must return a real page plus the total of matching rows.

    ``total`` is what proves the count is done by the database over the whole
    filtered set, not derived from the page that was returned.
    """
    created = [
        _make_order(client, f"PO-PAGE-{i}", ["A"])[0] for i in range(5)
    ]

    page = client.get("/api/production/orders",
                      params={"search": "PO-PAGE-", "skip": 0, "limit": 2}).json()
    assert page["total"] == 5, page
    assert page["count"] == 2
    assert page["has_more"] is True
    assert page["skip"] == 0 and page["limit"] == 2

    second = client.get("/api/production/orders",
                        params={"search": "PO-PAGE-", "skip": 2, "limit": 2}).json()
    assert second["count"] == 2
    assert second["has_more"] is True
    # Pages do not overlap.
    assert not ({o["project_id"] for o in page["orders"]}
                & {o["project_id"] for o in second["orders"]})

    last = client.get("/api/production/orders",
                      params={"search": "PO-PAGE-", "skip": 4, "limit": 2}).json()
    assert last["count"] == 1
    assert last["has_more"] is False

    for order_id in created:
        client.delete(f"/api/production/orders/{order_id}")


def test_list_orders_search_is_case_insensitive(client):
    order_id, _ = _make_order(client, "PO-CaseSensitive", ["A"])
    found = client.get("/api/production/orders",
                       params={"search": "casesensitive"}).json()
    assert [o["project_id"] for o in found["orders"]] == [order_id]
    client.delete(f"/api/production/orders/{order_id}")


def test_list_orders_status_filter_is_applied_in_sql(client):
    order_id, _ = _make_order(client, "PO-STATUS-FILTER", ["A"])
    statuses = client.get("/api/production/statuses",
                          params={"status_type": "Project"}).json()["statuses"]
    planning = next(s for s in statuses if s["status_name"] == "Planning")

    matching = client.get("/api/production/orders",
                          params={"status_id": planning["status_id"]}).json()
    assert order_id in [o["project_id"] for o in matching["orders"]]

    # A status id nobody has must return an empty page, not the whole table.
    empty = client.get("/api/production/orders", params={"status_id": 999_999}).json()
    assert empty["orders"] == []
    assert empty["total"] == 0

    client.delete(f"/api/production/orders/{order_id}")


# --------------------------------------------------------------------------- #
# Production report export
# --------------------------------------------------------------------------- #
def test_order_report_json(client):
    order_id, ids = _make_order(client, "PO-REPORT", ["A", "B"])
    client.post(f"/api/production/orders/{order_id}/steps/{ids[1]}/dependencies",
                json={"depends_on_task_id": ids[0]})
    client.post(f"/api/production/orders/{order_id}/milestones",
                json={"milestone_name": "Livraison", "due_date": "2026-12-15"})

    report = client.get(f"/api/production/orders/{order_id}/report").json()

    assert report["order"]["project_name"] == "PO-REPORT"
    assert report["progress"]["step_count"] == 2
    assert report["progress"]["blocked_step_count"] == 1
    assert [s["task_name"] for s in report["steps"]] == ["A", "B"]
    assert report["steps"][1]["is_blocked"] is True
    assert report["steps"][1]["is_overdue"] is False
    assert report["dependencies"][0]["depends_on_task_id"] == ids[0]
    assert [m["milestone_name"] for m in report["milestones"]] == ["Livraison"]
    assert report["generated_at"]

    client.delete(f"/api/production/orders/{order_id}")


def test_order_report_csv_is_a_downloadable_file(client):
    order_id, ids = _make_order(client, "PO-REPORT-CSV", ["A", "B"])
    client.post(f"/api/production/orders/{order_id}/milestones",
                json={"milestone_name": "Livraison", "due_date": "2026-12-15"})

    response = client.get(f"/api/production/orders/{order_id}/report.csv")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    assert order_id in response.headers["content-disposition"]

    lines = response.text.strip().splitlines()
    assert lines[0].startswith("section,position,task_id,task_name")
    # Two steps + one milestone.
    assert len(lines) == 4
    assert lines[1].startswith("step,1,")
    assert lines[3].startswith("milestone,")

    client.delete(f"/api/production/orders/{order_id}")


def test_order_report_csv_escapes_commas_in_names(client):
    """A step name with a comma must not break the CSV structure."""
    order_id, _ = _make_order(client, "PO-REPORT-ESCAPE", ["Coupe, pliage"])

    body = client.get(f"/api/production/orders/{order_id}/report.csv").text
    assert '"Coupe, pliage"' in body

    client.delete(f"/api/production/orders/{order_id}")


def test_order_report_of_missing_order_is_404(client):
    missing = "00000000-0000-0000-0000-000000000000"
    assert client.get(f"/api/production/orders/{missing}/report").status_code == 404
    assert client.get(f"/api/production/orders/{missing}/report.csv").status_code == 404
