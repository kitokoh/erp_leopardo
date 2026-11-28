"""
CRUD for project KPIs (table `kp_is`).

Every function here used to be a stub that logged a warning and returned
``[]`` / ``None`` / ``False``. The production order detail screen calls
``get_kpis_for_project()`` and rendered an empty KPI panel with no error, so the
feature looked implemented while nothing was ever stored. The table `kp_is`
already exists in the schema (Alembic a6de7289bbd6) with the columns used below,
so the functions are now real.

The module follows the same convention as the other ``app/db/cruds/projects``
modules: it is written against the sqlite3 DB-API and relies on the
``@_manage_conn`` decorator to supply a raw connection.
"""

import sqlite3
import logging
from datetime import datetime, timezone

from ..generic_crud import _manage_conn

logger = logging.getLogger(__name__)

# Columns a caller may write. `kpi_id` and the timestamps are managed here.
_WRITABLE_FIELDS = ("name", "value", "target", "unit", "trend")


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


@_manage_conn
def get_kpis_for_project(project_id: str, conn: sqlite3.Connection = None) -> list[dict]:
    """Returns every KPI attached to a project, oldest first."""
    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT * FROM kp_is WHERE project_id = ? ORDER BY kpi_id ASC",
            (project_id,),
        )
        return [dict(row) for row in cursor.fetchall()]
    except sqlite3.Error as e:
        logger.error("Error getting KPIs for project %s: %s", project_id, e, exc_info=True)
        return []


@_manage_conn
def get_kpi_by_id(kpi_id: int, conn: sqlite3.Connection = None) -> dict | None:
    """Returns one KPI by id, or None."""
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT * FROM kp_is WHERE kpi_id = ?", (kpi_id,))
        row = cursor.fetchone()
        return dict(row) if row else None
    except sqlite3.Error as e:
        logger.error("Error getting KPI %s: %s", kpi_id, e, exc_info=True)
        return None


@_manage_conn
def add_kpi_to_project(data: dict, conn: sqlite3.Connection = None) -> int | None:
    """
    Creates a KPI for a project.

    Required: ``project_id`` and ``name``. Optional: ``value``, ``target``,
    ``unit``, ``trend``. Returns the new ``kpi_id``, or None on failure.
    """
    project_id = data.get("project_id")
    name = (data.get("name") or "").strip()
    if not project_id or not name:
        logger.error("add_kpi_to_project: 'project_id' and 'name' are required.")
        return None

    now = _now_utc()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            INSERT INTO kp_is (project_id, name, value, target, trend, unit,
                               created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                project_id,
                name,
                data.get("value"),
                data.get("target"),
                data.get("trend"),
                data.get("unit"),
                now,
                now,
            ),
        )
        return cursor.lastrowid
    except sqlite3.Error as e:
        logger.error("Error adding KPI %r to project %s: %s", name, project_id, e,
                     exc_info=True)
        return None


@_manage_conn
def update_kpi(kpi_id: int, data: dict, conn: sqlite3.Connection = None) -> bool:
    """Updates the writable fields of a KPI. Returns True when a row changed."""
    fields = {k: v for k, v in data.items() if k in _WRITABLE_FIELDS}
    if not fields:
        logger.info("update_kpi: no writable field provided for KPI %s.", kpi_id)
        return False

    fields["updated_at"] = _now_utc()
    set_clause = ", ".join(f"{column} = ?" for column in fields)
    params = list(fields.values()) + [kpi_id]

    cursor = conn.cursor()
    try:
        cursor.execute(f"UPDATE kp_is SET {set_clause} WHERE kpi_id = ?", tuple(params))
        return cursor.rowcount > 0
    except sqlite3.Error as e:
        logger.error("Error updating KPI %s: %s", kpi_id, e, exc_info=True)
        return False


@_manage_conn
def delete_kpi(kpi_id: int, conn: sqlite3.Connection = None) -> bool:
    """Deletes a KPI. Returns True when a row was removed."""
    cursor = conn.cursor()
    try:
        cursor.execute("DELETE FROM kp_is WHERE kpi_id = ?", (kpi_id,))
        return cursor.rowcount > 0
    except sqlite3.Error as e:
        logger.error("Error deleting KPI %s: %s", kpi_id, e, exc_info=True)
        return False


@_manage_conn
def add_kpi(kpi_data: dict, conn: sqlite3.Connection = None) -> int | None:
    """
    Backwards-compatible alias of :func:`add_kpi_to_project`.

    Kept because the GUI imports this name; it is the same operation.
    """
    return add_kpi_to_project(kpi_data, conn=conn)


__all__ = [
    "get_kpis_for_project",
    "get_kpi_by_id",
    "add_kpi_to_project",
    "update_kpi",
    "delete_kpi",
    "add_kpi",
]
