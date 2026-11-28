"""
HTTP routes of the partner module.

Routes
------
GET    /api/partners                        list (filters: search, category, status, type, pagination)
POST   /api/partners                        register a partner
GET    /api/partners/search                 lightweight name search
GET    /api/partners/categories             list partner categories
POST   /api/partners/categories             create (or reuse) a category
DELETE /api/partners/categories/{id}        delete a category
GET    /api/partners/{partner_id}           read one partner
PATCH  /api/partners/{partner_id}           partial update
DELETE /api/partners/{partner_id}           delete a partner

Why this router exists
----------------------
The partner CRUD was reachable only from the PyQt5 dialogs: there was no partner
API. A B2B producer that subcontracts part of a project, or that buys from a
supplier, could not record that partner from the platform. This closes that gap
on the same pattern as the client module.

Every route declares its access gate (``require_module_read`` /
``require_module_write`` on the ``partners`` policy), so a new route cannot ship
without a permission decision.
"""

from __future__ import annotations

import functools
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.auth import get_current_active_user
from app.api.models import UserInDB
from app.partners import service
from app.partners.errors import PartnerError
from app.partners.schemas import (
    PartnerCategoryCreate,
    PartnerCategoryRead,
    PartnerCreate,
    PartnerPage,
    PartnerRead,
    PartnerUpdate,
)
from app.security.access import require_module_read, require_module_write

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/partners",
    tags=["Partners"],
    responses={404: {"description": "Not found"}},
)


def _handle_domain_errors(func):
    """Turns a ``PartnerError`` into the HTTP response its class declares."""

    @functools.wraps(func)
    async def wrapper(*args, **kwargs):
        try:
            return await func(*args, **kwargs)
        except PartnerError as exc:
            logger.info("Partner domain error on %s: %s", func.__name__, exc.detail)
            raise HTTPException(status_code=exc.status_code, detail=exc.to_dict()) from exc

    return wrapper


@router.get("", response_model=PartnerPage,
            dependencies=[Depends(require_module_read("partners"))],
            summary="List partners")
@_handle_domain_errors
async def list_partners_api(
    skip: int = Query(0, ge=0, description="Number of records to skip"),
    limit: int = Query(100, ge=1, le=500, description="Maximum number of records"),
    search: Optional[str] = Query(None, description="Case-insensitive match on the partner name"),
    category_id: Optional[int] = Query(None, description="Only partners in this category"),
    status_filter: Optional[str] = Query(None, alias="status", description="Only partners with this status"),
    partner_type: Optional[str] = Query(None, description="Only partners of this type"),
    current_user: UserInDB = Depends(get_current_active_user),
):
    rows, total = service.list_partners(
        skip=skip, limit=limit, search=search, category_id=category_id,
        status=status_filter, partner_type=partner_type,
    )
    return {
        "partners": rows,
        "total": total,
        "count": len(rows),
        "skip": skip,
        "limit": limit,
        "has_more": skip + len(rows) < total,
    }


@router.get("/search", response_model=list[PartnerRead],
            dependencies=[Depends(require_module_read("partners"))],
            summary="Search partners by name")
@_handle_domain_errors
async def search_partners_api(
    q: str = Query(..., min_length=1, description="Name fragment to search for"),
    limit: int = Query(10, ge=1, le=50),
    current_user: UserInDB = Depends(get_current_active_user),
):
    return service.search_partners(q, limit=limit)


@router.get("/categories", response_model=list[PartnerCategoryRead],
            dependencies=[Depends(require_module_read("partners"))],
            summary="List partner categories")
@_handle_domain_errors
async def list_partner_categories_api(
    current_user: UserInDB = Depends(get_current_active_user),
):
    return service.list_categories()


@router.post("/categories", response_model=PartnerCategoryRead,
             status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(require_module_write("partners"))],
             summary="Create (or reuse) a partner category")
@_handle_domain_errors
async def create_partner_category_api(
    payload: PartnerCategoryCreate,
    current_user: UserInDB = Depends(get_current_active_user),
):
    return service.create_category(payload)


@router.delete("/categories/{category_id}",
               dependencies=[Depends(require_module_write("partners"))],
               summary="Delete a partner category")
@_handle_domain_errors
async def delete_partner_category_api(
    category_id: int,
    current_user: UserInDB = Depends(get_current_active_user),
):
    return service.delete_category(category_id)


@router.post("", response_model=PartnerRead, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(require_module_write("partners"))],
             summary="Register a partner")
@_handle_domain_errors
async def create_partner_api(
    payload: PartnerCreate,
    current_user: UserInDB = Depends(get_current_active_user),
):
    return service.create_partner(payload)


@router.get("/{partner_id}", response_model=PartnerRead,
            dependencies=[Depends(require_module_read("partners"))],
            summary="Read one partner")
@_handle_domain_errors
async def get_partner_api(
    partner_id: str,
    current_user: UserInDB = Depends(get_current_active_user),
):
    return service.get_partner(partner_id)


@router.patch("/{partner_id}", response_model=PartnerRead,
              dependencies=[Depends(require_module_write("partners"))],
              summary="Update a partner")
@_handle_domain_errors
async def update_partner_api(
    partner_id: str,
    payload: PartnerUpdate,
    current_user: UserInDB = Depends(get_current_active_user),
):
    return service.update_partner(partner_id, payload)


@router.delete("/{partner_id}",
               dependencies=[Depends(require_module_write("partners"))],
               summary="Delete a partner")
@_handle_domain_errors
async def delete_partner_api(
    partner_id: str,
    current_user: UserInDB = Depends(get_current_active_user),
):
    return service.delete_partner(partner_id)


__all__ = ["router"]
