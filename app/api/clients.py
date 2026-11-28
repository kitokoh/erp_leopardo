"""
HTTP routes of the client module.

Routes
------
GET    /api/clients                 list (filters: search, category, status_id, pagination)
POST   /api/clients                 register a client
GET    /api/clients/search          lightweight name search (production order form)
GET    /api/clients/{client_id}     read one client
PATCH  /api/clients/{client_id}     partial update
DELETE /api/clients/{client_id}     soft delete

Why this router exists
----------------------
The production module validates the ``client_id`` of an order against the client
table, but no client API existed: a B2B producer could only register the
customer whose project it just won from the desktop GUI. This closes that gap,
so the whole flow — register the client, win the project, capture the steps,
run it — is doable from the platform.

Every route declares its access gate (``require_module_read`` /
``require_module_write`` on the ``clients`` policy), so a new route cannot ship
without a permission decision.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.api.auth import get_current_active_user
from app.api.models import UserInDB
from app.clients import export, service
from app.clients.errors import ClientError
from app.clients.schemas import ClientCreate, ClientPage, ClientRead, ClientUpdate
from app.db.session_manager import get_db
from app.security.access import require_module_read, require_module_write

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/clients",
    tags=["Clients"],
    responses={404: {"description": "Not found"}},
)


def _handle_domain_errors(func):
    """Turns a ``ClientError`` into the HTTP response its class declares."""
    import functools

    @functools.wraps(func)
    async def wrapper(*args, **kwargs):
        try:
            return await func(*args, **kwargs)
        except ClientError as exc:
            logger.info("Client domain error on %s: %s", func.__name__, exc.detail)
            raise HTTPException(status_code=exc.status_code, detail=exc.to_dict()) from exc

    return wrapper


@router.get("", response_model=ClientPage,
            dependencies=[Depends(require_module_read("clients"))],
            summary="List clients")
@_handle_domain_errors
async def list_clients_api(
    skip: int = Query(0, ge=0, description="Number of records to skip"),
    limit: int = Query(100, ge=1, le=500, description="Maximum number of records"),
    search: Optional[str] = Query(None, description="Case-insensitive match on name or company"),
    category: Optional[str] = Query(None, description="'grossiste' or 'producteur'"),
    status_id: Optional[int] = Query(None, description="Only clients with this status"),
    include_deleted: bool = Query(False, description="Include soft-deleted clients"),
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    rows, total = service.list_clients(
        db, skip=skip, limit=limit, search=search, category=category,
        status_id=status_id, include_deleted=include_deleted,
    )
    return {
        "clients": rows,
        "total": total,
        "count": len(rows),
        "skip": skip,
        "limit": limit,
        "has_more": skip + len(rows) < total,
    }


@router.get("/search", response_model=list[ClientRead],
            dependencies=[Depends(require_module_read("clients"))],
            summary="Search clients by name")
@_handle_domain_errors
async def search_clients_api(
    q: str = Query(..., min_length=1, description="Name fragment to search for"),
    limit: int = Query(10, ge=1, le=50),
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    return service.search_clients(db, q, limit=limit)


@router.post("", response_model=ClientRead, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(require_module_write("clients"))],
             summary="Register a client")
@_handle_domain_errors
async def create_client_api(
    payload: ClientCreate,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    # The creator is the authenticated user, never a value from the body.
    return service.create_client(db, payload, created_by_user_id=current_user.user_id)


@router.get("/export.csv",
            dependencies=[Depends(require_module_read("clients"))],
            summary="Export the client list as CSV")
@_handle_domain_errors
async def export_clients_csv_api(
    search: Optional[str] = Query(None, description="Case-insensitive match on name or company"),
    category: Optional[str] = Query(None, description="'grossiste' or 'producteur'"),
    status_id: Optional[int] = Query(None, description="Only clients with this status"),
    include_deleted: bool = Query(False, description="Include soft-deleted clients"),
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    """
    Exports the client list as CSV, with the same filters as the listing.

    The file is UTF-8 with a BOM so Excel opens the accents correctly, and the
    ``X-Export-Total`` / ``X-Export-Truncated`` headers state how many clients
    matched and whether the row cap cut the export short.
    """
    payload, total, truncated = export.build_csv(
        db, search=search, category=category, status_id=status_id,
        include_deleted=include_deleted,
    )
    filename = f"clients_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
    return Response(
        content=payload,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Export-Total": str(total),
            "X-Export-Truncated": "true" if truncated else "false",
        },
    )


@router.get("/export.pdf",
            dependencies=[Depends(require_module_read("clients"))],
            summary="Export the client list as PDF")
@_handle_domain_errors
async def export_clients_pdf_api(
    search: Optional[str] = Query(None, description="Case-insensitive match on name or company"),
    category: Optional[str] = Query(None, description="'grossiste' or 'producteur'"),
    status_id: Optional[int] = Query(None, description="Only clients with this status"),
    include_deleted: bool = Query(False, description="Include soft-deleted clients"),
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    """
    Exports the client list as a paginated PDF, with the same filters as the
    listing. The document states the filters and the generation date, so an
    exported list can be audited.
    """
    try:
        payload, total, truncated = export.build_pdf(
            db, search=search, category=category, status_id=status_id,
            include_deleted=include_deleted,
        )
    except RuntimeError as exc:
        # reportlab is an optional dependency of the API image: report it as an
        # unavailable feature rather than a server crash.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "pdf_export_unavailable", "detail": str(exc)},
        ) from exc

    filename = f"clients_{datetime.now().strftime('%Y%m%d_%H%M')}.pdf"
    return Response(
        content=payload,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Export-Total": str(total),
            "X-Export-Truncated": "true" if truncated else "false",
        },
    )


@router.get("/{client_id}", response_model=ClientRead,
            dependencies=[Depends(require_module_read("clients"))],
            summary="Read one client")
@_handle_domain_errors
async def get_client_api(
    client_id: str,
    include_deleted: bool = Query(False),
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    return service.get_client(db, client_id, include_deleted=include_deleted)


@router.patch("/{client_id}", response_model=ClientRead,
              dependencies=[Depends(require_module_write("clients"))],
              summary="Update a client")
@_handle_domain_errors
async def update_client_api(
    client_id: str,
    payload: ClientUpdate,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    return service.update_client(db, client_id, payload)


@router.delete("/{client_id}",
               dependencies=[Depends(require_module_write("clients"))],
               summary="Soft-delete a client")
@_handle_domain_errors
async def delete_client_api(
    client_id: str,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    return service.delete_client(db, client_id)


__all__ = ["router"]
