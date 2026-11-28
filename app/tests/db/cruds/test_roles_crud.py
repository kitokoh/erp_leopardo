"""
Tests for ``app/db/cruds/users/roles_crud.py``.

These were written against an API that no longer exists: they called
``add_role(name, description, conn=conn)`` and ``get_role_by_name(name,
conn=conn)``, while the real signatures are ``add_role(db: Session, role_name,
description=None)`` and ``get_role_by_name(db: Session, role_name)`` — a
SQLAlchemy session, no ``conn`` keyword. They also called
``initialize_database()`` with no argument, which now requires an
``app_config``.

They now run against a real, migrated SQLite database (Alembic head) and the
real signatures.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/db/cruds/test_roles_crud.py -q
"""

import uuid

from app.db.cruds.users import roles_crud
from app.tests.db.alembic_db import migrated_session  # noqa: F401 - fixture


def _unique(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def test_add_role_success(migrated_session):
    name = _unique("RoleTest")
    role = roles_crud.add_role(migrated_session, name, "A test role")

    assert role is not None
    assert role.role_id is not None
    assert role.role_name == name
    assert role.description == "A test role"


def test_add_role_duplicate_name(migrated_session):
    name = _unique("Duplicate")
    assert roles_crud.add_role(migrated_session, name, "First instance") is not None

    # ``roles.role_name`` is UNIQUE: the second insert must fail and return None
    # rather than raise.
    assert roles_crud.add_role(migrated_session, name, "Second instance") is None


def test_get_role_by_id_exists(migrated_session):
    name = _unique("ById")
    role = roles_crud.add_role(migrated_session, name)

    fetched = roles_crud.get_role_by_id(role.role_id, conn=migrated_session)
    assert fetched is not None
    assert fetched["role_name"] == name


def test_get_role_by_id_not_exists(migrated_session):
    assert roles_crud.get_role_by_id(999999, conn=migrated_session) is None


def test_get_role_by_name_exists(migrated_session):
    name = _unique("ByName")
    roles_crud.add_role(migrated_session, name)

    fetched = roles_crud.get_role_by_name(migrated_session, name)
    assert fetched is not None
    assert fetched.role_name == name


def test_get_role_by_name_not_exists(migrated_session):
    assert roles_crud.get_role_by_name(migrated_session, "NonExistentRole") is None


def test_list_roles_on_a_freshly_migrated_database(migrated_session):
    """
    A freshly migrated database has no role rows: the migrations create the
    table, the seeders fill it. The listing must therefore return an empty list
    rather than fail.
    """
    roles = roles_crud.list_roles(conn=migrated_session)
    assert isinstance(roles, list)
    assert roles == []


def test_list_roles_with_data(migrated_session):
    first = _unique("ListA")
    second = _unique("ListB")
    roles_crud.add_role(migrated_session, first)
    roles_crud.add_role(migrated_session, second)

    names = {row["role_name"] for row in roles_crud.list_roles(conn=migrated_session)}
    assert first in names
    assert second in names


def test_add_role_without_description(migrated_session):
    name = _unique("NoDesc")
    role = roles_crud.add_role(migrated_session, name)

    assert role is not None
    assert role.description is None

    fetched = roles_crud.get_role_by_id(role.role_id, conn=migrated_session)
    assert fetched["description"] is None


def test_update_role(migrated_session):
    name = _unique("ToUpdate")
    role = roles_crud.add_role(migrated_session, name, "Before")

    new_name = _unique("Updated")
    assert roles_crud.update_role(role.role_id, new_name, "After", conn=migrated_session) is True

    fetched = roles_crud.get_role_by_id(role.role_id, conn=migrated_session)
    assert fetched["role_name"] == new_name
    assert fetched["description"] == "After"


def test_delete_role(migrated_session):
    name = _unique("ToDelete")
    role = roles_crud.add_role(migrated_session, name)

    assert roles_crud.delete_role(role.role_id, conn=migrated_session) is True
    assert roles_crud.get_role_by_id(role.role_id, conn=migrated_session) is None


def test_is_role_used(migrated_session):
    """A role with no user attached is unused."""
    unused = roles_crud.add_role(migrated_session, _unique("Unused"))
    assert roles_crud.is_role_used(unused.role_id, conn=migrated_session) is False
