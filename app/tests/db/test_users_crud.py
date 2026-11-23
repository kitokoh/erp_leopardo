"""
Tests for app/db/cruds/users/users_crud.py.

These tests were previously written against an API and a schema that no longer
exist:

  * they created a hand-written `Users` table with `password_hash`, `salt` and a
    `role` TEXT column, while the real schema (Alembic a6de7289bbd6) has
    `hashed_password`, `role_id` (FK to `roles`) and no `salt` column at all;
  * they called `users_crud.add_user(data_dict, conn=...)` and expected a
    `{'success': ..., 'id': ...}` dict, while the real signature is
    `add_user(db, username, password, role_id, full_name, email)` returning the
    new user_id (or None).

They now run against a real, migrated SQLite database (Alembic head), so they
exercise the same schema the application uses.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/db/test_users_crud.py -q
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
    db_path = str(tmp_path_factory.mktemp("userscrud") / "test.db")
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


@pytest.fixture()
def role(db):
    """A role to attach users to (users.role_id is a FK to roles)."""
    from app.db.cruds.users import roles_crud

    existing = roles_crud.get_role_by_name(db, "TestRole")
    if existing:
        return existing
    created = roles_crud.add_role(db, "TestRole", "Role used by the user CRUD tests")
    assert created is not None
    return created


def _make_user(db, role, suffix="1"):
    from app.db.cruds.users import users_crud

    username = f"testuser{suffix}_{uuid.uuid4().hex[:6]}"
    user_id = users_crud.add_user(
        db=db,
        username=username,
        password="Password123!",
        role_id=role.role_id,
        full_name=f"Test User {suffix}",
        email=f"{username}@example.com",
    )
    assert user_id, "add_user must return the new user_id"
    return user_id, username


def test_add_user_persists_hashed_password(db, role):
    """The password must be hashed, never stored in clear."""
    from app.db.cruds.users import users_crud

    user_id, username = _make_user(db, role, "hash")

    row = users_crud.get_user_by_id(db, user_id)
    assert row is not None
    assert row["username"] == username
    assert row["hashed_password"] != "Password123!"
    assert len(row["hashed_password"]) > 20
    assert row["role_name"] == "TestRole"


def test_add_user_requires_username_password_and_role(db, role):
    """Missing mandatory arguments must be rejected, not silently stored."""
    from app.db.cruds.users import users_crud

    assert users_crud.add_user(db, username="", password="Password123!", role_id=role.role_id) is None
    assert users_crud.add_user(db, username="someone", password="", role_id=role.role_id) is None
    assert users_crud.add_user(db, username="someone", password="Password123!", role_id=None) is None


def test_add_user_rejects_duplicate_username(db, role):
    """username is UNIQUE in the schema: a duplicate must not be created."""
    from app.db.cruds.users import users_crud

    _, username = _make_user(db, role, "dup")

    duplicate = users_crud.add_user(
        db=db, username=username, password="Password123!",
        role_id=role.role_id, email=f"other_{uuid.uuid4().hex[:6]}@example.com",
    )
    assert duplicate is None


def test_get_user_by_username_returns_orm_object(db, role):
    from app.db.cruds.users import users_crud

    user_id, username = _make_user(db, role, "byname")

    user = users_crud.get_user_by_username(db, username)
    assert user is not None
    assert user.user_id == user_id
    assert user.username == username


def test_get_user_by_username_ignores_unknown_user(db):
    from app.db.cruds.users import users_crud

    assert users_crud.get_user_by_username(db, "does_not_exist_at_all") is None


def test_verify_user_password_accepts_correct_password(db, role):
    from app.db.cruds.users import users_crud

    user_id, username = _make_user(db, role, "verify")

    user = users_crud.verify_user_password(db, username, "Password123!")
    assert user is not None
    assert user.user_id == user_id


def test_verify_user_password_rejects_wrong_password(db, role):
    from app.db.cruds.users import users_crud

    _, username = _make_user(db, role, "wrongpw")

    assert users_crud.verify_user_password(db, username, "NotThePassword!") is None


def test_verify_user_password_rejects_inactive_user(db, role):
    from app.db.cruds.users import users_crud

    user_id, username = _make_user(db, role, "inactive")
    assert users_crud.set_user_active_status(db, user_id, False) is True

    assert users_crud.verify_user_password(db, username, "Password123!") is None


def test_update_user_password_changes_the_hash(db, role):
    from app.db.cruds.users import users_crud

    user_id, username = _make_user(db, role, "updatepw")
    before = users_crud.get_user_by_id(db, user_id)["hashed_password"]

    assert users_crud.update_user_password(db, user_id, "BrandNewPassword456!") is True

    after = users_crud.get_user_by_id(db, user_id)["hashed_password"]
    assert after != before
    assert users_crud.verify_user_password(db, username, "BrandNewPassword456!") is not None
    assert users_crud.verify_user_password(db, username, "Password123!") is None


def test_soft_delete_user_hides_it_from_listing(db, role):
    from app.db.cruds.users import users_crud

    user_id, username = _make_user(db, role, "softdel")
    other_id, _ = _make_user(db, role, "deleter")

    assert users_crud.soft_delete_user(db, user_id, other_id) is True

    row = users_crud.get_user_by_id(db, user_id)
    assert row["is_deleted"] in (1, True)
    assert row["is_active"] in (0, False)
    assert row["deleted_at"] is not None

    visible = [u["user_id"] for u in users_crud.list_users(db)]
    assert user_id not in visible

    with_deleted = [u["user_id"] for u in users_crud.list_users(db, include_deleted=True)]
    assert user_id in with_deleted


def test_soft_delete_user_cannot_delete_self(db, role):
    from app.db.cruds.users import users_crud

    user_id, _ = _make_user(db, role, "selfdel")

    assert users_crud.soft_delete_user(db, user_id, user_id) is False


def test_list_users_filters_by_role(db, role):
    from app.db.cruds.users import users_crud

    user_id, _ = _make_user(db, role, "filter")

    listed = users_crud.list_users(db, role_id_filter=role.role_id)
    assert user_id in [u["user_id"] for u in listed]
