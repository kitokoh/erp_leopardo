"""
Application settings API.

``application_settings`` is the key/value store that drives the whole platform
(template visibility, invoice numbering, feature switches). It had **no HTTP
surface**: the only way to read or change a setting was the PyQt5 settings page,
so an operator could not inspect or fix a setting from the platform.

The store is deliberately generic, which makes it dangerous to expose blindly:
a caller who can write any key can change invoice numbering or hide every
template. The module therefore carries the ``settings`` policy — every role may
read, only administrators may write — and the write route refuses keys that are
managed by a dedicated module (invoice sequence, template visibility), pointing
the caller at the route that owns them.
"""

from __future__ import annotations

import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.db.cruds.misc import application_settings_crud
from app.security.access import require_module_read, require_module_write

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/settings",
    tags=["Application Settings"],
)

# Keys owned by a dedicated module. Writing them through the generic store would
# bypass the rules of that module (for example the invoice sequence must only
# move forward through ``get_next_invoice_number``).
RESERVED_KEY_PREFIXES = (
    "last_invoice_sequence_",
    "template_visibility_",
)


class SettingOut(BaseModel):
    key: str
    value: Optional[str] = None


class SettingUpdate(BaseModel):
    value: str = Field(..., description="New value, stored as text")


def _assert_not_reserved(key: str) -> None:
    for prefix in RESERVED_KEY_PREFIXES:
        if key.startswith(prefix):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "setting_key_reserved",
                    "detail": (
                        f"Setting '{key}' is managed by its own module and cannot be "
                        f"written through the generic settings store."
                    ),
                },
            )


@router.get(
    "",
    response_model=List[SettingOut],
    dependencies=[Depends(require_module_read("settings"))],
    summary="List application settings",
)
def list_settings_api(
    prefix: Optional[str] = Query(None, description="Only keys starting with this prefix"),
    limit: int = Query(200, ge=1, le=1000),
):
    """
    Lists the application settings, optionally filtered by key prefix.

    The filter and the limit are applied in SQL, so a large settings table does
    not have to be loaded whole.
    """
    from app.db.connection import get_raw_sqlite_connection

    conn = get_raw_sqlite_connection()
    try:
        sql = "SELECT setting_key, setting_value FROM application_settings"
        params: list = []
        if prefix:
            sql += " WHERE setting_key LIKE ?"
            params.append(f"{prefix}%")
        sql += " ORDER BY setting_key LIMIT ?"
        params.append(int(limit))
        rows = conn.execute(sql, tuple(params)).fetchall()
        return [SettingOut(key=row["setting_key"], value=row["setting_value"]) for row in rows]
    finally:
        conn.close()


@router.get(
    "/{key}",
    response_model=SettingOut,
    dependencies=[Depends(require_module_read("settings"))],
    summary="Read one application setting",
)
def get_setting_api(key: str):
    """Returns one setting, or 404 when it is not defined."""
    value = application_settings_crud.get_setting(key, default=None)
    if value is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "setting_not_found", "detail": f"No setting '{key}'."},
        )
    return SettingOut(key=key, value=str(value))


@router.put(
    "/{key}",
    response_model=SettingOut,
    dependencies=[Depends(require_module_write("settings"))],
    summary="Create or update one application setting",
)
def set_setting_api(key: str, payload: SettingUpdate):
    """
    Creates or updates a setting.

    Reserved keys are refused: they belong to a module that owns their rules.
    """
    _assert_not_reserved(key)
    if not application_settings_crud.set_setting(key, payload.value):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"code": "setting_write_failed", "detail": f"Could not write '{key}'."},
        )
    return SettingOut(key=key, value=payload.value)
