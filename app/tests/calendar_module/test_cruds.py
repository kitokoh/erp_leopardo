"""
Tests for the calendar module CRUDs (company settings and user events).

The previous version of this file was written against a package layout that no
longer exists::

    from calendar_module.models import ...
    from db.init_schema import initialize_database
    from db.connection import get_db_connection

The modules live under ``app.calendar_module`` and ``app.db``, and
``initialize_database()`` now requires an ``app_config`` argument. The file also
seeded a ``Users`` table with ``password_hash``/``salt`` columns — the real
table is ``users`` with ``hashed_password`` — and patched
``db.connection.get_db_connection``, a function that takes no arguments.

These tests run against a real, Alembic-migrated SQLite database and use the
CRUDs with their real signatures (``conn=`` is a raw ``sqlite3`` connection).

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/calendar_module/test_cruds.py -q
"""

import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from app.calendar_module.cruds import (
    CompanyCalendarSettingsCRUD,
    UserCalendarEventsCRUD,
)
from app.calendar_module.models import CompanyCalendarSettings, UserCalendarEvent
from app.tests.db.alembic_db import migrated_sqlite  # noqa: F401 - fixture


class _ConnWithUser:
    """
    A ``sqlite3.Connection`` that also carries the seeded ``user_id``.

    ``sqlite3.Connection`` has no ``__dict__``, so an attribute cannot be set on
    it directly; this thin proxy forwards everything to the real connection.
    """

    def __init__(self, connection, user_id: str):
        self._connection = connection
        self.user_id = user_id

    def __getattr__(self, name):
        return getattr(self._connection, name)


@pytest.fixture()
def conn(migrated_sqlite):
    """A migrated database with one user, in autocommit mode."""
    connection = migrated_sqlite
    connection.isolation_level = None

    user_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    connection.execute(
        "INSERT INTO users (user_id, username, email, hashed_password, full_name, "
        "is_active, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
        (user_id, f"cal_{user_id[:6]}", f"{user_id[:6]}@test.com", "x", "Calendar Test", now, now),
    )
    connection.commit()
    return _ConnWithUser(connection, user_id)


# --------------------------------------------------------------------------- #
# Company calendar settings
# --------------------------------------------------------------------------- #
def test_save_new_settings(conn):
    crud = CompanyCalendarSettingsCRUD()
    settings = CompanyCalendarSettings(
        user_id=conn.user_id, business_type="B2B", activity_category="Tech",
        country_iso="FR", region="IDF",
    )

    saved = crud.save_settings(settings, conn=conn)
    assert saved is not None
    assert saved.user_id == conn.user_id
    assert saved.country_iso == "FR"
    assert saved.region == "IDF"


def test_get_settings_by_user_id(conn):
    crud = CompanyCalendarSettingsCRUD()
    crud.save_settings(
        CompanyCalendarSettings(
            user_id=conn.user_id, business_type="B2C",
            activity_category="Retail", country_iso="US", region="CA",
        ),
        conn=conn,
    )

    retrieved = crud.get_settings_by_user_id(conn.user_id, conn=conn)
    assert retrieved is not None
    assert retrieved.country_iso == "US"
    assert retrieved.business_type == "B2C"


def test_get_settings_for_unknown_user_returns_none(conn):
    crud = CompanyCalendarSettingsCRUD()
    assert crud.get_settings_by_user_id(str(uuid.uuid4()), conn=conn) is None


def test_update_existing_settings(conn):
    crud = CompanyCalendarSettingsCRUD()
    crud.save_settings(
        CompanyCalendarSettings(
            user_id=conn.user_id, business_type="B2B",
            activity_category="Software", country_iso="DE",
        ),
        conn=conn,
    )

    updated = crud.save_settings(
        CompanyCalendarSettings(
            user_id=conn.user_id, business_type="Both",
            activity_category="Consulting", country_iso="DE", region="BY",
        ),
        conn=conn,
    )
    assert updated is not None
    assert updated.business_type == "Both"
    assert updated.region == "BY"

    refetched = crud.get_settings_by_user_id(conn.user_id, conn=conn)
    assert refetched.business_type == "Both"
    # Saving twice must update the existing row, not create a second one.
    rows = conn.execute(
        "SELECT COUNT(*) FROM company_calendar_settings WHERE user_id = ?",
        (conn.user_id,),
    ).fetchone()[0]
    assert rows == 1


# --------------------------------------------------------------------------- #
# User calendar events
# --------------------------------------------------------------------------- #
def test_add_event(conn):
    crud = UserCalendarEventsCRUD()
    event = UserCalendarEvent(
        user_id=conn.user_id, event_date=date(2024, 1, 15),
        event_type="WorkDay", description="Team Meeting",
    )

    added = crud.add_event(event, conn=conn)
    assert added is not None
    assert added.id is not None
    assert added.description == "Team Meeting"
    assert added.event_date == date(2024, 1, 15)


def test_get_events_by_user_id(conn):
    crud = UserCalendarEventsCRUD()
    crud.add_event(
        UserCalendarEvent(user_id=conn.user_id, event_date=date(2024, 2, 10),
                          event_type="RemoteWork", description="Project X"),
        conn=conn,
    )
    crud.add_event(
        UserCalendarEvent(user_id=conn.user_id, event_date=date(2024, 2, 12),
                          event_type="Holiday", description="Public Holiday"),
        conn=conn,
    )

    events = crud.get_events_by_user_id(conn.user_id, conn=conn)
    assert len(events) == 2


def test_get_events_by_user_id_with_date_range(conn):
    crud = UserCalendarEventsCRUD()
    today = date.today()
    for offset, description in [(0, "Event 1"), (2, "Event 2"), (5, "Event 3")]:
        crud.add_event(
            UserCalendarEvent(user_id=conn.user_id, event_date=today + timedelta(days=offset),
                              event_type="WorkDay", description=description),
            conn=conn,
        )

    in_range = crud.get_events_by_user_id(
        conn.user_id, start_date=today, end_date=today + timedelta(days=3), conn=conn
    )
    assert len(in_range) == 2
    assert {e.description for e in in_range} == {"Event 1", "Event 2"}

    only_middle = crud.get_events_by_user_id(
        conn.user_id, start_date=today + timedelta(days=1),
        end_date=today + timedelta(days=3), conn=conn,
    )
    assert len(only_middle) == 1
    assert only_middle[0].description == "Event 2"


def test_update_event(conn):
    crud = UserCalendarEventsCRUD()
    added = crud.add_event(
        UserCalendarEvent(user_id=conn.user_id, event_date=date(2024, 3, 5),
                          event_type="WorkDay", description="Initial Description"),
        conn=conn,
    )
    assert added is not None and added.id is not None

    updated = crud.update_event(
        added.id, {"description": "Updated Description", "event_type": "RemoteWork"}, conn=conn
    )
    assert updated is not None
    assert updated.description == "Updated Description"
    assert updated.event_type == "RemoteWork"

    refetched = crud.get_event_by_id(added.id, conn=conn)
    assert refetched is not None
    assert refetched.description == "Updated Description"


def test_delete_event(conn):
    crud = UserCalendarEventsCRUD()
    added = crud.add_event(
        UserCalendarEvent(user_id=conn.user_id, event_date=date(2024, 4, 1),
                          event_type="OtherPersonal", description="To Be Deleted"),
        conn=conn,
    )
    assert added is not None and added.id is not None

    assert crud.delete_event(added.id, conn=conn)
    assert crud.get_event_by_id(added.id, conn=conn) is None
