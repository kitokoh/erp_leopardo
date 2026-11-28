"""
Tests for app/db/cruds/misc/asset_assignments_crud.py.

The previous version built its own in-memory schema with PascalCase table names
(``CompanyAssets``, ``CompanyPersonnel``, ``AssetAssignments``) — tables the
application never creates — and called a helper ``_create_sample_asset_data``
that was never defined, so three tests raised ``AttributeError`` before reaching
any assertion.

These tests now run against a real database migrated to Alembic head, with the
real snake_case tables (``company_assets``, ``company_personnel``,
``asset_assignments``) and the real CRUD instance.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/db/test_asset_assignments_crud.py -q
"""

import os
import subprocess
import sys
import uuid
from datetime import datetime, timedelta, timezone

import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


@pytest.fixture(scope="module")
def conn(tmp_path_factory):
    """A raw sqlite3 connection to a freshly migrated database."""
    db_path = str(tmp_path_factory.mktemp("asset_assignments") / "test.db")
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
def assignments_crud():
    from app.db.cruds.misc.asset_assignments_crud import asset_assignments_crud
    return asset_assignments_crud


@pytest.fixture()
def assets_crud():
    # ``company_assets_crud`` is a *module* of functions (``add_asset``,
    # ``get_asset_by_id``, ...), unlike ``asset_media_links_crud`` which exposes
    # an instance. Importing the module keeps both call styles working.
    from app.db.cruds.misc import company_assets_crud
    return company_assets_crud


@pytest.fixture(autouse=True)
def clean_tables(conn):
    """Each test starts from empty assignment/asset/personnel tables."""
    conn.execute("DELETE FROM asset_assignments")
    conn.execute("DELETE FROM company_assets")
    conn.execute("DELETE FROM company_personnel")
    conn.execute("DELETE FROM companies")
    conn.commit()


@pytest.fixture()
def company_id(conn):
    """
    A company row.

    ``company_personnel.company_id`` is a real foreign key to ``companies``, so
    inserting personnel without a company raises ``FOREIGN KEY constraint
    failed``. The old in-memory schema had no such constraint, which is why the
    test never needed one.
    """
    company_id = f"COMP-{uuid.uuid4().hex[:8]}"
    conn.execute(
        "INSERT INTO companies (company_id, company_name) VALUES (?, ?)",
        (company_id, "Test Company"),
    )
    conn.commit()
    return company_id


@pytest.fixture()
def sample_asset_id(conn, assets_crud):
    asset_id = assets_crud.add_asset(
        {
            "asset_name": "Test Asset for Assignment",
            "asset_type": "Tool",
            "current_status": "In Stock",
            "serial_number": f"SN-ASSET-{uuid.uuid4().hex[:8]}",
        },
        conn=conn,
    )
    assert asset_id is not None, "Setup: could not create the sample asset"
    return asset_id


@pytest.fixture()
def sample_personnel_id(conn, company_id):
    """A personnel row, inserted directly (the personnel CRUD is out of scope)."""
    now_iso = datetime.now(timezone.utc).isoformat()
    cursor = conn.execute(
        """INSERT INTO company_personnel (company_id, name, role, email, created_at)
           VALUES (?, ?, ?, ?, ?)""",
        (company_id, "Test Assignee", "Technician",
         f"assignee.{uuid.uuid4().hex[:8]}@example.com", now_iso),
    )
    conn.commit()
    return cursor.lastrowid


def _assignment_data(asset_id, personnel_id, **overrides):
    data = {
        "asset_id": asset_id,
        "personnel_id": personnel_id,
        "assignment_date": datetime.now(timezone.utc).isoformat(),
        "assignment_status": "Assigned",
        "expected_return_date": (
            datetime.now(timezone.utc) + timedelta(days=30)
        ).isoformat(),
        "notes": "Standard assignment for testing.",
    }
    data.update(overrides)
    return data


def _new_asset(conn, assets_crud, name, serial):
    return assets_crud.add_asset(
        {
            "asset_name": name,
            "asset_type": "Tool",
            "current_status": "In Stock",
            "serial_number": serial,
        },
        conn=conn,
    )


def test_add_assignment_success(conn, assignments_crud, sample_asset_id, sample_personnel_id):
    data = _assignment_data(sample_asset_id, sample_personnel_id)
    assignment_id = assignments_crud.add_assignment(data, conn=conn)

    assert assignment_id is not None
    assert isinstance(assignment_id, str)

    fetched = assignments_crud.get_assignment_by_id(assignment_id, conn=conn)
    assert fetched is not None
    assert fetched["asset_id"] == sample_asset_id
    assert fetched["personnel_id"] == sample_personnel_id
    assert fetched["assignment_status"] == data["assignment_status"]
    assert fetched["created_at"] is not None
    assert fetched["updated_at"] is not None
    assert fetched["created_at"] == fetched["updated_at"]


def test_add_assignment_required_fields(conn, assignments_crud, sample_asset_id, sample_personnel_id):
    minimal = {
        "asset_id": sample_asset_id,
        "personnel_id": sample_personnel_id,
        "assignment_date": datetime.now(timezone.utc).isoformat(),
        "assignment_status": "Status",
    }
    for field in list(minimal.keys()):
        data_copy = dict(minimal)
        del data_copy[field]
        assert assignments_crud.add_assignment(data_copy, conn=conn) is None, (
            f"Assignment creation should fail if '{field}' is missing."
        )


def test_add_assignment_fk_constraints(conn, assignments_crud, sample_asset_id, sample_personnel_id):
    # Non-existent asset_id
    assert assignments_crud.add_assignment(
        _assignment_data(str(uuid.uuid4()), sample_personnel_id), conn=conn
    ) is None, "Assignment should fail with a non-existent asset_id."

    # Non-existent personnel_id
    assert assignments_crud.add_assignment(
        _assignment_data(sample_asset_id, sample_personnel_id + 1000), conn=conn
    ) is None, "Assignment should fail with a non-existent personnel_id."


def test_get_assignment_by_id_existing(conn, assignments_crud, sample_asset_id, sample_personnel_id):
    assignment_id = assignments_crud.add_assignment(
        _assignment_data(sample_asset_id, sample_personnel_id), conn=conn
    )
    fetched = assignments_crud.get_assignment_by_id(assignment_id, conn=conn)
    assert fetched is not None
    assert fetched["assignment_id"] == assignment_id


def test_get_assignment_by_id_non_existent(conn, assignments_crud):
    assert assignments_crud.get_assignment_by_id(str(uuid.uuid4()), conn=conn) is None


def test_get_assignments_for_asset(conn, assignments_crud, assets_crud, sample_asset_id, sample_personnel_id):
    assignments_crud.add_assignment(
        _assignment_data(sample_asset_id, sample_personnel_id, notes="First assignment for asset"),
        conn=conn,
    )

    other_asset_id = _new_asset(conn, assets_crud, "Other Asset", f"SN-OTHER-{uuid.uuid4().hex[:6]}")
    assignments_crud.add_assignment(
        _assignment_data(other_asset_id, sample_personnel_id, notes="Assignment for other asset"),
        conn=conn,
    )

    asset_assignments = assignments_crud.get_assignments_for_asset(sample_asset_id, conn=conn)
    assert len(asset_assignments) == 1
    assert asset_assignments[0]["notes"] == "First assignment for asset"

    # Status filter
    assignments_crud.add_assignment(
        _assignment_data(sample_asset_id, sample_personnel_id,
                         assignment_status="Returned", notes="Returned item"),
        conn=conn,
    )
    active = assignments_crud.get_assignments_for_asset(
        sample_asset_id, filters={"assignment_status": "Assigned"}, conn=conn
    )
    assert len(active) == 1
    assert active[0]["notes"] == "First assignment for asset"


def test_get_assignments_for_asset_no_assignments(conn, assignments_crud, assets_crud):
    asset_id = _new_asset(conn, assets_crud, "Unassigned Asset", f"SN-UNASSIGN-{uuid.uuid4().hex[:6]}")
    assert assignments_crud.get_assignments_for_asset(asset_id, conn=conn) == []


def test_get_assignments_for_personnel(conn, assignments_crud, company_id, sample_asset_id, sample_personnel_id):
    assignments_crud.add_assignment(
        _assignment_data(sample_asset_id, sample_personnel_id,
                         notes="First assignment for personnel"),
        conn=conn,
    )

    cursor = conn.execute(
        """INSERT INTO company_personnel (company_id, name, role, email)
           VALUES (?, ?, ?, ?)""",
        (company_id, "Other Employee", "Manager",
         f"other.{uuid.uuid4().hex[:8]}@example.com"),
    )
    other_personnel_id = cursor.lastrowid
    conn.commit()

    assignments_crud.add_assignment(
        _assignment_data(sample_asset_id, other_personnel_id,
                         notes="Assignment for other personnel"),
        conn=conn,
    )

    personnel_assignments = assignments_crud.get_assignments_for_personnel(
        sample_personnel_id, conn=conn
    )
    assert len(personnel_assignments) == 1
    assert personnel_assignments[0]["notes"] == "First assignment for personnel"

    assignments_crud.add_assignment(
        _assignment_data(sample_asset_id, sample_personnel_id,
                         assignment_status="Pending", notes="Pending item for personnel"),
        conn=conn,
    )
    assigned = assignments_crud.get_assignments_for_personnel(
        sample_personnel_id, filters={"assignment_status": "Assigned"}, conn=conn
    )
    assert len(assigned) == 1
    assert assigned[0]["notes"] == "First assignment for personnel"


def test_get_assignments_for_personnel_no_assignments(conn, assignments_crud, company_id):
    cursor = conn.execute(
        """INSERT INTO company_personnel (company_id, name, role, email)
           VALUES (?, ?, ?, ?)""",
        (company_id, "Unassigned Employee", "Intern",
         f"unassigned.{uuid.uuid4().hex[:8]}@example.com"),
    )
    personnel_id = cursor.lastrowid
    conn.commit()
    assert assignments_crud.get_assignments_for_personnel(personnel_id, conn=conn) == []


def test_get_all_assignments(conn, assignments_crud, sample_asset_id, sample_personnel_id):
    assignments_crud.add_assignment(
        _assignment_data(sample_asset_id, sample_personnel_id, notes="All Assign 1"), conn=conn
    )
    assignments_crud.add_assignment(
        _assignment_data(sample_asset_id, sample_personnel_id,
                         assignment_status="Returned", notes="All Assign 2"),
        conn=conn,
    )

    assert len(assignments_crud.get_all_assignments(conn=conn)) == 2

    returned = assignments_crud.get_all_assignments(
        filters={"assignment_status": "Returned"}, conn=conn
    )
    assert len(returned) == 1
    assert returned[0]["notes"] == "All Assign 2"

    assignments_crud.add_assignment(
        _assignment_data(sample_asset_id, sample_personnel_id, notes="All Assign 3"), conn=conn
    )
    paginated = assignments_crud.get_all_assignments(limit=2, offset=1, conn=conn)
    assert len(paginated) == 2
    notes = {a["notes"] for a in paginated}
    assert "All Assign 1" in notes
    assert "All Assign 2" in notes


def test_update_assignment_success(conn, assignments_crud, sample_asset_id, sample_personnel_id):
    assignment_id = assignments_crud.add_assignment(
        _assignment_data(sample_asset_id, sample_personnel_id), conn=conn
    )
    original = assignments_crud.get_assignment_by_id(assignment_id, conn=conn)
    original_updated_at = datetime.fromisoformat(
        original["updated_at"].replace("Z", "+00:00")
    )

    updated = assignments_crud.update_assignment(
        assignment_id,
        {
            "assignment_status": "Returned",
            "actual_return_date": datetime.now(timezone.utc).isoformat(),
            "notes": "Asset returned by user.",
        },
        conn=conn,
    )
    assert updated

    fetched = assignments_crud.get_assignment_by_id(assignment_id, conn=conn)
    assert fetched["assignment_status"] == "Returned"
    assert fetched["notes"] == "Asset returned by user."
    assert fetched["actual_return_date"] is not None

    new_updated_at = datetime.fromisoformat(fetched["updated_at"].replace("Z", "+00:00"))
    assert new_updated_at > original_updated_at


def test_update_assignment_non_existent(conn, assignments_crud):
    assert not assignments_crud.update_assignment(
        str(uuid.uuid4()), {"notes": "No such assignment"}, conn=conn
    )


def test_delete_assignment_success(conn, assignments_crud, sample_asset_id, sample_personnel_id):
    assignment_id = assignments_crud.add_assignment(
        _assignment_data(sample_asset_id, sample_personnel_id), conn=conn
    )
    assert assignments_crud.get_assignment_by_id(assignment_id, conn=conn) is not None

    assert assignments_crud.delete_assignment(assignment_id, conn=conn)
    assert assignments_crud.get_assignment_by_id(assignment_id, conn=conn) is None


def test_delete_assignment_non_existent(conn, assignments_crud):
    assert not assignments_crud.delete_assignment(str(uuid.uuid4()), conn=conn)
