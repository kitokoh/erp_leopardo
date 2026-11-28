"""
Calendar API — company calendar settings and per-user events.

Every route was **unauthenticated**: the ``Depends(get_current_active_user)``
lines were commented out placeholders, so anyone who could reach the API could
read and write any user's calendar. The module now carries the same two gates as
the rest of the platform:

* a module gate (``require_module_read`` / ``require_module_write``) that
  answers "may this role touch the calendar at all?";
* a per-record check that answers "may this caller touch THIS user's calendar?".

The per-record rule is "own calendar, or Administrator". It is enforced on the
``user_id`` taken from the **authenticated user**, never from the request body:
the body's ``user_id`` is overwritten, so a caller cannot write into someone
else's calendar by naming them.
"""

import logging
from datetime import date
from typing import List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, status

from app.security.access import require_module_read, require_module_write
from app.security.policies import canonical_role

from .cruds import company_calendar_settings_crud, user_calendar_events_crud
from .models import CompanyCalendarSettings, UserCalendarEvent

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/calendar",
    tags=["Calendar Management"],
)

# Roles allowed to act on another user's calendar.
ADMIN_ROLES = frozenset({"Administrator", "super_admin"})


def _is_admin(user) -> bool:
    return canonical_role(getattr(user, "role", None)) in ADMIN_ROLES


def _assert_own_calendar_or_admin(user, target_user_id: str) -> None:
    """
    Raises 403 unless the caller is an administrator or the target user.

    A caller may only ever touch their own calendar; an administrator may touch
    anyone's (that is what makes the module administrable).
    """
    if _is_admin(user) or user.user_id == target_user_id:
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={
            "code": "calendar_record_forbidden",
            "detail": (
                f"User '{user.user_id}' may not access the calendar of "
                f"'{target_user_id}'."
            ),
        },
    )


# --- Company Calendar Settings Endpoints ---


@router.post(
    "/settings/",
    response_model=CompanyCalendarSettings,
    summary="Create or update the caller's company calendar settings",
)
async def create_or_update_company_settings(
    settings: CompanyCalendarSettings = Body(...),
    current_user=Depends(require_module_write("calendar")),
):
    """
    Creates or updates the company calendar settings of the authenticated user.

    ``user_id`` is forced to the authenticated user: the body value is ignored,
    so settings can never be written onto another account.
    """
    settings.user_id = current_user.user_id
    saved_settings = company_calendar_settings_crud.save_settings(settings)
    if not saved_settings:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not save company calendar settings.",
        )
    return saved_settings


@router.get(
    "/settings/{user_id}",
    response_model=Optional[CompanyCalendarSettings],
    summary="Read one user's company calendar settings",
)
async def get_company_settings(
    user_id: str,
    current_user=Depends(require_module_read("calendar")),
):
    """Retrieves the company calendar settings of ``user_id``."""
    _assert_own_calendar_or_admin(current_user, user_id)
    return company_calendar_settings_crud.get_settings_by_user_id(user_id)


# --- User Calendar Event Endpoints ---


@router.post(
    "/events/",
    response_model=UserCalendarEvent,
    summary="Add a calendar event for the caller",
)
async def add_user_event(
    event: UserCalendarEvent = Body(...),
    current_user=Depends(require_module_write("calendar")),
):
    """
    Adds a calendar event for the authenticated user.

    ``user_id`` is forced to the authenticated user (see the settings route).
    """
    event.user_id = current_user.user_id
    new_event = user_calendar_events_crud.add_event(event)
    if not new_event:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not add calendar event.",
        )
    return new_event


@router.get(
    "/events/{user_id}",
    response_model=List[UserCalendarEvent],
    summary="List one user's calendar events",
)
async def get_user_events(
    user_id: str,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    current_user=Depends(require_module_read("calendar")),
):
    """Retrieves the calendar events of ``user_id``, optionally date-filtered."""
    _assert_own_calendar_or_admin(current_user, user_id)
    return user_calendar_events_crud.get_events_by_user_id(
        user_id, start_date=start_date, end_date=end_date
    )


@router.put(
    "/events/{event_id}",
    response_model=UserCalendarEvent,
    summary="Update one calendar event",
)
async def update_user_event(
    event_id: int,
    event_update_data: dict = Body(...),
    current_user=Depends(require_module_write("calendar")),
):
    """
    Updates an existing calendar event.

    The event is loaded first so its owner can be checked: without that check a
    caller could update any event by guessing its id. ``user_id`` cannot be
    changed by the payload — moving an event to another calendar is not an
    update, it is a transfer, and it is not offered.
    """
    existing_event = user_calendar_events_crud.get_event_by_id(event_id)
    if not existing_event:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Event with id {event_id} not found.",
        )
    _assert_own_calendar_or_admin(current_user, existing_event.user_id)

    payload = dict(event_update_data)
    payload.pop("user_id", None)
    payload.pop("id", None)

    updated_event = user_calendar_events_crud.update_event(event_id, payload)
    if not updated_event:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Event with id {event_id} not found or update failed.",
        )
    return updated_event


@router.delete(
    "/events/{event_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete one calendar event",
)
async def delete_user_event(
    event_id: int,
    current_user=Depends(require_module_write("calendar")),
):
    """Deletes a calendar event, after checking that the caller owns it."""
    existing_event = user_calendar_events_crud.get_event_by_id(event_id)
    if not existing_event:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Event with id {event_id} not found.",
        )
    _assert_own_calendar_or_admin(current_user, existing_event.user_id)

    if not user_calendar_events_crud.delete_event(event_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Event with id {event_id} not found or delete failed.",
        )
    return None
