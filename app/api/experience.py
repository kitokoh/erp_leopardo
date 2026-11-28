"""
HTTP routes of the experience module.

An experience is a past project / portfolio entry. The CRUD
(``app.db.cruds.misc.experience_crud``) was reachable only from the PyQt5
widget and speaks raw ``sqlite3``; this router exposes it on the platform.

Routes
------
GET    /api/experience                list (filters + SQL pagination)
POST   /api/experience                create an experience
GET    /api/experience/{id}           read one experience
PATCH  /api/experience/{id}           update one experience
DELETE /api/experience/{id}           delete one experience

Every route declares its access gate on the ``experience`` policy.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.api.auth import get_current_active_user
from app.api.models import UserInDB
from app.db.session_manager import get_db
from app.models.db.misc.experiences import Experience
from app.security.access import require_module_read, require_module_write

router = APIRouter(
    prefix="/api/experience",
    tags=["Experience"],
    responses={404: {"description": "Not found"}},
)


class ExperienceCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    description: Optional[str] = None
    experience_date: Optional[date] = None
    type: Optional[str] = Field(None, max_length=100)


class ExperienceUpdate(BaseModel):
    title: Optional[str] = Field(None, min_length=1, max_length=200)
    description: Optional[str] = None
    experience_date: Optional[date] = None
    type: Optional[str] = Field(None, max_length=100)


class ExperienceRead(BaseModel):
    experience_id: str
    title: Optional[str] = None
    description: Optional[str] = None
    experience_date: Optional[date] = None
    type: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    user_id: Optional[str] = None

    model_config = {"from_attributes": True}


class ExperiencePage(BaseModel):
    experiences: list[ExperienceRead]
    total: int
    count: int
    skip: int
    limit: int
    has_more: bool


def _experience_query(
    db: Session,
    *,
    search: Optional[str] = None,
    type_filter: Optional[str] = None,
    user_id: Optional[str] = None,
):
    """Shared predicate of the experience listing and its count."""
    query = db.query(Experience)
    if type_filter:
        query = query.filter(Experience.type == type_filter)
    if user_id:
        query = query.filter(Experience.user_id == user_id)
    if search and not search.isspace():
        pattern = f"%{search.lower()}%"
        query = query.filter(
            or_(
                func.lower(Experience.title).like(pattern),
                func.lower(Experience.description).like(pattern),
            )
        )
    return query


@router.get("", response_model=ExperiencePage,
            dependencies=[Depends(require_module_read("experience"))],
            summary="List experiences")
def list_experiences_api(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    search: Optional[str] = Query(None, description="Case-insensitive match on title or description"),
    type: Optional[str] = Query(None, description="Exact experience type"),
    user_id: Optional[str] = Query(None, description="Only experiences of this user"),
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    query = _experience_query(db, search=search, type_filter=type, user_id=user_id)
    total = query.count()
    rows = query.order_by(Experience.experience_date.desc()).offset(skip).limit(limit).all()
    return {
        "experiences": rows,
        "total": total,
        "count": len(rows),
        "skip": skip,
        "limit": limit,
        "has_more": skip + len(rows) < total,
    }


@router.post("", response_model=ExperienceRead, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(require_module_write("experience"))],
             summary="Create an experience")
def create_experience_api(
    payload: ExperienceCreate,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    now = datetime.utcnow()
    experience = Experience(
        experience_id=str(uuid.uuid4()),
        title=payload.title,
        description=payload.description,
        experience_date=payload.experience_date,
        type=payload.type,
        created_at=now,
        updated_at=now,
        # The author is the authenticated user, never a value from the body.
        user_id=current_user.user_id,
    )
    db.add(experience)
    db.commit()
    db.refresh(experience)
    return experience


@router.get("/{experience_id}", response_model=ExperienceRead,
            dependencies=[Depends(require_module_read("experience"))],
            summary="Read an experience")
def get_experience_api(
    experience_id: str,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    experience = db.query(Experience).filter(Experience.experience_id == experience_id).first()
    if experience is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Experience not found")
    return experience


@router.patch("/{experience_id}", response_model=ExperienceRead,
              dependencies=[Depends(require_module_write("experience"))],
              summary="Update an experience")
def update_experience_api(
    experience_id: str,
    payload: ExperienceUpdate,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    experience = db.query(Experience).filter(Experience.experience_id == experience_id).first()
    if experience is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Experience not found")

    data = payload.model_dump(exclude_unset=True)
    if not data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "empty_update", "detail": "No field to update was provided."},
        )
    for field, value in data.items():
        setattr(experience, field, value)
    experience.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(experience)
    return experience


@router.delete("/{experience_id}", status_code=status.HTTP_204_NO_CONTENT,
               dependencies=[Depends(require_module_write("experience"))],
               summary="Delete an experience")
def delete_experience_api(
    experience_id: str,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    experience = db.query(Experience).filter(Experience.experience_id == experience_id).first()
    if experience is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Experience not found")
    db.delete(experience)
    db.commit()
    return None
