"""
HTTP routes of the transporters module.

A transporter is a logistics partner. The CRUD
(``app.db.cruds.misc.transporters_crud``) was reachable only from the PyQt5
dialog and speaks raw ``sqlite3``; this router exposes it on the platform.

Routes
------
GET    /api/transporters                list (filters + SQL pagination)
POST   /api/transporters                create a transporter
GET    /api/transporters/{id}           read one transporter
PATCH  /api/transporters/{id}           update one transporter
DELETE /api/transporters/{id}           delete one transporter

Every route declares its access gate on the ``transporters`` policy.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.api.auth import get_current_active_user
from app.api.models import UserInDB
from app.db.session_manager import get_db
from app.models.db.misc.transporters import Transporter
from app.security.access import require_module_read, require_module_write

router = APIRouter(
    prefix="/api/transporters",
    tags=["Transporters"],
    responses={404: {"description": "Not found"}},
)


class TransporterCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    contact_person: Optional[str] = Field(None, max_length=200)
    phone: Optional[str] = Field(None, max_length=50)
    email: Optional[str] = Field(None, max_length=200)
    address: Optional[str] = None
    service_area: Optional[str] = None
    notes: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    current_cargo: Optional[str] = None


class TransporterUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=200)
    contact_person: Optional[str] = Field(None, max_length=200)
    phone: Optional[str] = Field(None, max_length=50)
    email: Optional[str] = Field(None, max_length=200)
    address: Optional[str] = None
    service_area: Optional[str] = None
    notes: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    current_cargo: Optional[str] = None


class TransporterRead(BaseModel):
    transporter_id: str
    name: Optional[str] = None
    contact_person: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    address: Optional[str] = None
    service_area: Optional[str] = None
    notes: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    current_cargo: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class TransporterPage(BaseModel):
    transporters: list[TransporterRead]
    total: int
    count: int
    skip: int
    limit: int
    has_more: bool


def _transporters_query(
    db: Session,
    *,
    search: Optional[str] = None,
    service_area: Optional[str] = None,
):
    """Shared predicate of the transporter listing and its count."""
    query = db.query(Transporter)
    if service_area:
        query = query.filter(Transporter.service_area == service_area)
    if search and not search.isspace():
        pattern = f"%{search.lower()}%"
        query = query.filter(
            or_(
                func.lower(Transporter.name).like(pattern),
                func.lower(Transporter.contact_person).like(pattern),
                func.lower(Transporter.email).like(pattern),
            )
        )
    return query


@router.get("", response_model=TransporterPage,
            dependencies=[Depends(require_module_read("transporters"))],
            summary="List transporters")
def list_transporters_api(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    search: Optional[str] = Query(None, description="Case-insensitive match on name, contact or email"),
    service_area: Optional[str] = Query(None, description="Exact service area"),
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    query = _transporters_query(db, search=search, service_area=service_area)
    total = query.count()
    rows = query.order_by(Transporter.name).offset(skip).limit(limit).all()
    return {
        "transporters": rows,
        "total": total,
        "count": len(rows),
        "skip": skip,
        "limit": limit,
        "has_more": skip + len(rows) < total,
    }


@router.post("", response_model=TransporterRead, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(require_module_write("transporters"))],
             summary="Create a transporter")
def create_transporter_api(
    payload: TransporterCreate,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    now = datetime.utcnow()
    transporter = Transporter(
        transporter_id=str(uuid.uuid4()),
        **payload.model_dump(),
        created_at=now,
        updated_at=now,
    )
    db.add(transporter)
    db.commit()
    db.refresh(transporter)
    return transporter


@router.get("/{transporter_id}", response_model=TransporterRead,
            dependencies=[Depends(require_module_read("transporters"))],
            summary="Read a transporter")
def get_transporter_api(
    transporter_id: str,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    transporter = db.query(Transporter).filter(Transporter.transporter_id == transporter_id).first()
    if transporter is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Transporter not found")
    return transporter


@router.patch("/{transporter_id}", response_model=TransporterRead,
              dependencies=[Depends(require_module_write("transporters"))],
              summary="Update a transporter")
def update_transporter_api(
    transporter_id: str,
    payload: TransporterUpdate,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    transporter = db.query(Transporter).filter(Transporter.transporter_id == transporter_id).first()
    if transporter is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Transporter not found")

    data = payload.model_dump(exclude_unset=True)
    if not data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "empty_update", "detail": "No field to update was provided."},
        )
    for field, value in data.items():
        setattr(transporter, field, value)
    transporter.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(transporter)
    return transporter


@router.delete("/{transporter_id}", status_code=status.HTTP_204_NO_CONTENT,
               dependencies=[Depends(require_module_write("transporters"))],
               summary="Delete a transporter")
def delete_transporter_api(
    transporter_id: str,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    transporter = db.query(Transporter).filter(Transporter.transporter_id == transporter_id).first()
    if transporter is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Transporter not found")
    db.delete(transporter)
    db.commit()
    return None
