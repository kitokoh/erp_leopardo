"""
HTTP routes of the referents module.

A referent is a client that acts as a commercial reference, classified by
location. The CRUD (``app.db.cruds.misc.referents_crud``) was reachable only
from the PyQt5 dialogs and speaks raw ``sqlite3``; this router exposes it on the
platform, on the same pattern as the client and partner modules.

Routes
------
GET    /api/referents                 list (filters + SQL pagination)
POST   /api/referents                 promote a client to referent
GET    /api/referents/{referent_id}   read one referent
PATCH  /api/referents/{referent_id}   update one referent
DELETE /api/referents/{referent_id}   delete one referent

Every route declares its access gate on the ``referents`` policy.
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
from app.models.db.clients.client import Client
from app.models.db.locations.country import Country
from app.models.db.misc.referents import Referent
from app.security.access import require_module_read, require_module_write

router = APIRouter(
    prefix="/api/referents",
    tags=["Referents"],
    responses={404: {"description": "Not found"}},
)


class ReferentCreate(BaseModel):
    client_id: str = Field(..., min_length=1)
    country_id: int
    region_id: Optional[int] = None
    city_id: Optional[int] = None
    notes: Optional[str] = None
    referent_since: Optional[datetime] = None


class ReferentUpdate(BaseModel):
    country_id: Optional[int] = None
    region_id: Optional[int] = None
    city_id: Optional[int] = None
    notes: Optional[str] = None
    referent_since: Optional[datetime] = None
    is_active: Optional[bool] = None


class ReferentRead(BaseModel):
    referent_id: str
    client_id: str
    client_name: Optional[str] = None
    country_id: int
    region_id: Optional[int] = None
    city_id: Optional[int] = None
    referent_since: Optional[datetime] = None
    notes: Optional[str] = None
    is_active: Optional[bool] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    created_by_user_id: Optional[str] = None


class ReferentPage(BaseModel):
    referents: list[ReferentRead]
    total: int
    count: int
    skip: int
    limit: int
    has_more: bool


def _to_read(referent: Referent, client_name: Optional[str]) -> ReferentRead:
    return ReferentRead(
        referent_id=referent.referent_id,
        client_id=referent.client_id,
        client_name=client_name,
        country_id=referent.country_id,
        region_id=referent.region_id,
        city_id=referent.city_id,
        referent_since=referent.referent_since,
        notes=referent.notes,
        is_active=referent.is_active,
        created_at=referent.created_at,
        updated_at=referent.updated_at,
        created_by_user_id=referent.created_by_user_id,
    )


def _referents_query(
    db: Session,
    *,
    search: Optional[str] = None,
    country_id: Optional[int] = None,
    is_active: Optional[bool] = None,
):
    """Shared predicate of the referent listing and its count."""
    query = db.query(Referent)
    if country_id is not None:
        query = query.filter(Referent.country_id == country_id)
    if is_active is not None:
        query = query.filter(Referent.is_active == is_active)
    if search and not search.isspace():
        pattern = f"%{search.lower()}%"
        # The searchable text lives on the client, so the predicate joins it.
        query = query.join(Client, Client.client_id == Referent.client_id).filter(
            or_(
                func.lower(Client.client_name).like(pattern),
                func.lower(Client.company_name).like(pattern),
            )
        )
    return query


@router.get("", response_model=ReferentPage,
            dependencies=[Depends(require_module_read("referents"))],
            summary="List referents")
def list_referents_api(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    search: Optional[str] = Query(None, description="Case-insensitive match on the client name or company"),
    country_id: Optional[int] = Query(None, description="Only referents in this country"),
    is_active: Optional[bool] = Query(None, description="Only active / inactive referents"),
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    query = _referents_query(db, search=search, country_id=country_id, is_active=is_active)
    total = query.count()
    rows = query.order_by(Referent.created_at.desc()).offset(skip).limit(limit).all()

    client_ids = [row.client_id for row in rows]
    names = {}
    if client_ids:
        for client in db.query(Client).filter(Client.client_id.in_(client_ids)).all():
            names[client.client_id] = client.client_name

    return {
        "referents": [_to_read(row, names.get(row.client_id)) for row in rows],
        "total": total,
        "count": len(rows),
        "skip": skip,
        "limit": limit,
        "has_more": skip + len(rows) < total,
    }


@router.post("", response_model=ReferentRead, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(require_module_write("referents"))],
             summary="Promote a client to referent")
def create_referent_api(
    payload: ReferentCreate,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    client = db.query(Client).filter(Client.client_id == payload.client_id).first()
    if client is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "unknown_client",
                "detail": f"No client with id '{payload.client_id}'.",
            },
        )
    if db.query(Country).filter(Country.country_id == payload.country_id).first() is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "unknown_country",
                "detail": f"No country with id '{payload.country_id}'.",
            },
        )
    # ``referents.client_id`` is UNIQUE: a client is a referent once.
    if db.query(Referent).filter(Referent.client_id == payload.client_id).first() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "client_already_referent",
                "detail": f"Client '{payload.client_id}' is already a referent.",
            },
        )

    now = datetime.utcnow()
    referent = Referent(
        referent_id=str(uuid.uuid4()),
        client_id=payload.client_id,
        country_id=payload.country_id,
        region_id=payload.region_id,
        city_id=payload.city_id,
        notes=payload.notes,
        referent_since=payload.referent_since or now,
        is_active=True,
        created_at=now,
        updated_at=now,
        created_by_user_id=current_user.user_id,
    )
    db.add(referent)
    db.commit()
    db.refresh(referent)
    return _to_read(referent, client.client_name)


@router.get("/{referent_id}", response_model=ReferentRead,
            dependencies=[Depends(require_module_read("referents"))],
            summary="Read a referent")
def get_referent_api(
    referent_id: str,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    referent = db.query(Referent).filter(Referent.referent_id == referent_id).first()
    if referent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Referent not found")
    client = db.query(Client).filter(Client.client_id == referent.client_id).first()
    return _to_read(referent, client.client_name if client else None)


@router.patch("/{referent_id}", response_model=ReferentRead,
              dependencies=[Depends(require_module_write("referents"))],
              summary="Update a referent")
def update_referent_api(
    referent_id: str,
    payload: ReferentUpdate,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    referent = db.query(Referent).filter(Referent.referent_id == referent_id).first()
    if referent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Referent not found")

    data = payload.model_dump(exclude_unset=True)
    if not data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "empty_update", "detail": "No field to update was provided."},
        )
    if "country_id" in data and db.query(Country).filter(Country.country_id == data["country_id"]).first() is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "unknown_country",
                "detail": f"No country with id '{data['country_id']}'.",
            },
        )

    for field, value in data.items():
        setattr(referent, field, value)
    referent.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(referent)

    client = db.query(Client).filter(Client.client_id == referent.client_id).first()
    return _to_read(referent, client.client_name if client else None)


@router.delete("/{referent_id}", status_code=status.HTTP_204_NO_CONTENT,
               dependencies=[Depends(require_module_write("referents"))],
               summary="Delete a referent")
def delete_referent_api(
    referent_id: str,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    referent = db.query(Referent).filter(Referent.referent_id == referent_id).first()
    if referent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Referent not found")
    db.delete(referent)
    db.commit()
    return None
