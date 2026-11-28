"""
CRUD operations for the personal calendar module.

Two things were wrong here and both made the module unusable:

* the table names were ``CompanyCalendarSettings`` / ``UserCalendarEvents``
  (PascalCase). The schema created by the initial migration holds
  ``company_calendar_settings`` / ``user_calendar_events``, so every query
  raised ``no such table`` and the API answered 500;
* the calls into ``GenericCRUD`` used the wrong signatures —
  ``self.get_by_id(event_id, conn=conn)`` while the base method is
  ``get_by_id(table_name, id_column, item_id, conn)``, and
  ``super().delete(...)`` which does not exist (the base method is
  ``delete_by_id``). ``update`` returns a ``bool``, not a dict, so
  ``update_result.get('success')`` raised ``AttributeError``.

The module now talks to the real tables and to the real base-class API.
"""

import logging
import sqlite3
from datetime import date
from typing import Any, Dict, List, Optional

from app.db.cruds.generic_crud import GenericCRUD, _manage_conn

from .models import CompanyCalendarSettings, UserCalendarEvent

logger = logging.getLogger(__name__)

# Table names as created by the initial Alembic migration.
COMPANY_SETTINGS_TABLE = "company_calendar_settings"
USER_EVENTS_TABLE = "user_calendar_events"


class CompanyCalendarSettingsCRUD(GenericCRUD):
    """Reads and writes the per-user company calendar settings."""

    def __init__(self):
        super().__init__(table_name=COMPANY_SETTINGS_TABLE, primary_key="id")

    @_manage_conn
    def get_settings_by_user_id(
        self, user_id: str, conn: sqlite3.Connection = None
    ) -> Optional[CompanyCalendarSettings]:
        """Fetches calendar settings for a given user_id."""
        try:
            cursor = conn.execute(
                f"SELECT * FROM {self.table_name} WHERE user_id = ?", (user_id,)
            )
            row = cursor.fetchone()
            if row:
                return CompanyCalendarSettings(**dict(row))
            return None
        except sqlite3.Error as e:
            logger.error(
                "Error fetching company calendar settings for user %s: %s", user_id, e
            )
            return None

    @_manage_conn
    def save_settings(
        self, settings: CompanyCalendarSettings, conn: sqlite3.Connection = None
    ) -> Optional[CompanyCalendarSettings]:
        """
        Saves or updates calendar settings for a user.

        ``user_id`` carries a UNIQUE constraint, so the row is upserted on it
        rather than on the surrogate ``id``: a caller that does not know the id
        (the normal case — the API receives only the settings body) still
        updates the existing row instead of failing on the unique index.
        """
        try:
            existing = self.get_settings_by_user_id(settings.user_id, conn=conn)
            if existing is not None:
                conn.execute(
                    f"""UPDATE {self.table_name} SET
                            business_type = ?, activity_category = ?,
                            country_iso = ?, region = ?
                        WHERE user_id = ?""",
                    (
                        settings.business_type,
                        settings.activity_category,
                        settings.country_iso,
                        settings.region,
                        settings.user_id,
                    ),
                )
            else:
                conn.execute(
                    f"""INSERT INTO {self.table_name}
                            (user_id, business_type, activity_category, country_iso, region)
                        VALUES (?, ?, ?, ?, ?)""",
                    (
                        settings.user_id,
                        settings.business_type,
                        settings.activity_category,
                        settings.country_iso,
                        settings.region,
                    ),
                )
            return self.get_settings_by_user_id(settings.user_id, conn=conn)
        except sqlite3.Error as e:
            logger.error(
                "Error saving company calendar settings for user %s: %s",
                settings.user_id,
                e,
            )
            return None


class UserCalendarEventsCRUD(GenericCRUD):
    """Reads and writes the per-user calendar events."""

    def __init__(self):
        super().__init__(table_name=USER_EVENTS_TABLE, primary_key="id")

    @_manage_conn
    def add_event(
        self, event: UserCalendarEvent, conn: sqlite3.Connection = None
    ) -> Optional[UserCalendarEvent]:
        """Adds a new calendar event for a user."""
        try:
            cursor = conn.execute(
                f"""INSERT INTO {self.table_name}
                        (user_id, event_date, event_type, description)
                    VALUES (?, ?, ?, ?)""",
                (
                    event.user_id,
                    event.event_date.isoformat(),
                    event.event_type,
                    event.description,
                ),
            )
            event_id = cursor.lastrowid
            if event_id:
                return self.get_event_by_id(event_id, conn=conn)
            return None
        except sqlite3.Error as e:
            logger.error("Error adding calendar event for user %s: %s", event.user_id, e)
            return None

    @_manage_conn
    def get_event_by_id(
        self, event_id: int, conn: sqlite3.Connection = None
    ) -> Optional[UserCalendarEvent]:
        """
        Fetches one event by its id.

        The base ``get_by_id`` returns a plain dict; the API and the update
        path both need the Pydantic model, so the conversion happens here.
        """
        row = super().get_by_id(self.table_name, self.primary_key, event_id, conn=conn)
        if not row:
            return None
        return UserCalendarEvent(**row)

    @_manage_conn
    def get_events_by_user_id(
        self,
        user_id: str,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        conn: sqlite3.Connection = None,
    ) -> List[UserCalendarEvent]:
        """Fetches calendar events for a given user_id, optionally date-filtered."""
        sql = f"SELECT * FROM {self.table_name} WHERE user_id = ?"
        params: List[Any] = [user_id]

        if start_date:
            sql += " AND event_date >= ?"
            params.append(start_date.isoformat())
        if end_date:
            sql += " AND event_date <= ?"
            params.append(end_date.isoformat())

        sql += " ORDER BY event_date"

        try:
            cursor = conn.execute(sql, params)
            return [UserCalendarEvent(**dict(row)) for row in cursor.fetchall()]
        except sqlite3.Error as e:
            logger.error("Error fetching calendar events for user %s: %s", user_id, e)
            return []

    @_manage_conn
    def update_event(
        self,
        event_id: int,
        event_update_data: Dict[str, Any],
        conn: sqlite3.Connection = None,
    ) -> Optional[UserCalendarEvent]:
        """
        Updates an existing calendar event.

        ``GenericCRUD.update`` returns a bool, so the previous
        ``update_result.get('success')`` raised ``AttributeError`` on every
        call. The boolean is used directly now.
        """
        data = dict(event_update_data)
        if isinstance(data.get("event_date"), date):
            data["event_date"] = data["event_date"].isoformat()

        updated = super().update(event_id, data, conn=conn)
        if not updated:
            return None
        return self.get_event_by_id(event_id, conn=conn)

    @_manage_conn
    def delete_event(self, event_id: int, conn: sqlite3.Connection = None) -> bool:
        """Deletes a calendar event by its ID."""
        return super().delete_by_id(self.table_name, self.primary_key, event_id, conn=conn)


# Instantiate CRUD classes for easy import
company_calendar_settings_crud = CompanyCalendarSettingsCRUD()
user_calendar_events_crud = UserCalendarEventsCRUD()

__all__ = [
    "company_calendar_settings_crud",
    "user_calendar_events_crud",
    "CompanyCalendarSettingsCRUD",
    "UserCalendarEventsCRUD",
]
