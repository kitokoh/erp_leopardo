"""
HTTP routes of the document-notes module.

Routes
------
GET    /api/notes/default                 list default notes (filters + SQL pagination)
POST   /api/notes/default                 create a default note
GET    /api/notes/default/{note_id}       read one default note
PATCH  /api/notes/default/{note_id}       update a default note
DELETE /api/notes/default/{note_id}       delete a default note
GET    /api/notes/order/{document_id}     notes attached to one order document
POST   /api/notes/order/{document_id}     upsert the note of one order document
DELETE /api/notes/order/{document_id}     delete the note of one order document

Why this router exists
----------------------
The notes CRUD (``app.db.cruds.misc.notes_crud``) was reachable only from the
PyQt5 dialogs, and it speaks raw ``sqlite3``. A note is not a private remark: it
is the paragraph that every generated document of a given type carries, so it
must be editable from the platform and it must be readable by whoever produces
the document.

The listing is paginated **in SQL** (``WHERE`` / ``OFFSET`` / ``LIMIT``) and the
total is a ``COUNT(*)`` on the same predicate, so a page and its total cannot
disagree.

Every route declares its access gate on the ``notes`` policy.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.api.auth import get_current_active_user
from app.api.models import UserInDB
from app.db.session_manager import get_db
from app.models.db.documents.defaultdocumentnotes import Defaultdocumentnotes
from app.models.db.documents.client_documents import ClientDocument
from app.models.db.orders.commandedocumentnotes import Commandedocumentnotes
from app.security.access import require_module_read, require_module_write

router = APIRouter(
    prefix="/api/notes",
    tags=["Document notes"],
    responses={404: {"description": "Not found"}},
)


# --- Schemas ---------------------------------------------------------------


class DefaultNoteCreate(BaseModel):
    document_type: str = Field(..., min_length=1, max_length=100)
    language_code: str = Field(..., min_length=1, max_length=20)
    note_content: str = Field(..., min_length=1)


class DefaultNoteUpdate(BaseModel):
    document_type: Optional[str] = Field(None, min_length=1, max_length=100)
    language_code: Optional[str] = Field(None, min_length=1, max_length=20)
    note_content: Optional[str] = Field(None, min_length=1)


class DefaultNoteRead(BaseModel):
    id: int
    document_type: str
    language_code: str
    note_content: str
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class DefaultNotePage(BaseModel):
    notes: list[DefaultNoteRead]
    total: int
    count: int
    skip: int
    limit: int
    has_more: bool


class OrderNoteCreate(BaseModel):
    note_content: str = Field(..., min_length=1)
    language_code: Optional[str] = Field(None, max_length=20)


class OrderNoteRead(BaseModel):
    id: int
    commande_document_id: str
    note_content: str
    language_code: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


# --- Helpers ---------------------------------------------------------------


def _default_notes_query(
    db: Session,
    *,
    document_type: Optional[str] = None,
    language_code: Optional[str] = None,
    search: Optional[str] = None,
):
    """Shared predicate of the default-note listing and its count."""
    query = db.query(Defaultdocumentnotes)
    if document_type:
        query = query.filter(Defaultdocumentnotes.document_type == document_type)
    if language_code:
        query = query.filter(Defaultdocumentnotes.language_code == language_code)
    if search and not search.isspace():
        pattern = f"%{search.lower()}%"
        query = query.filter(
            or_(
                func.lower(Defaultdocumentnotes.note_content).like(pattern),
                func.lower(Defaultdocumentnotes.document_type).like(pattern),
            )
        )
    return query


# --- Default notes ---------------------------------------------------------


@router.get("/default", response_model=DefaultNotePage,
            dependencies=[Depends(require_module_read("notes"))],
            summary="List default document notes")
def list_default_notes_api(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    document_type: Optional[str] = Query(None, description="Exact document type"),
    language_code: Optional[str] = Query(None, description="Exact language code"),
    search: Optional[str] = Query(None, description="Case-insensitive match on content or type"),
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    query = _default_notes_query(
        db, document_type=document_type, language_code=language_code, search=search
    )
    total = query.count()
    rows = (
        query.order_by(Defaultdocumentnotes.document_type, Defaultdocumentnotes.language_code)
        .offset(skip)
        .limit(limit)
        .all()
    )
    return {
        "notes": rows,
        "total": total,
        "count": len(rows),
        "skip": skip,
        "limit": limit,
        "has_more": skip + len(rows) < total,
    }


@router.post("/default", response_model=DefaultNoteRead, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(require_module_write("notes"))],
             summary="Create a default document note")
def create_default_note_api(
    payload: DefaultNoteCreate,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    # (document_type, language_code) is the natural key of a default note: two
    # notes for the same pair would make the generated document ambiguous.
    existing = (
        db.query(Defaultdocumentnotes)
        .filter(
            Defaultdocumentnotes.document_type == payload.document_type,
            Defaultdocumentnotes.language_code == payload.language_code,
        )
        .first()
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "note_already_exists",
                "detail": (
                    f"A default note already exists for document type "
                    f"'{payload.document_type}' and language '{payload.language_code}'."
                ),
            },
        )

    now = datetime.utcnow()
    note = Defaultdocumentnotes(
        document_type=payload.document_type,
        language_code=payload.language_code,
        note_content=payload.note_content,
        created_at=now,
        updated_at=now,
    )
    db.add(note)
    db.commit()
    db.refresh(note)
    return note


@router.get("/default/{note_id}", response_model=DefaultNoteRead,
            dependencies=[Depends(require_module_read("notes"))],
            summary="Read a default document note")
def get_default_note_api(
    note_id: int,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    note = db.query(Defaultdocumentnotes).filter(Defaultdocumentnotes.id == note_id).first()
    if note is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Default note not found")
    return note


@router.patch("/default/{note_id}", response_model=DefaultNoteRead,
              dependencies=[Depends(require_module_write("notes"))],
              summary="Update a default document note")
def update_default_note_api(
    note_id: int,
    payload: DefaultNoteUpdate,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    note = db.query(Defaultdocumentnotes).filter(Defaultdocumentnotes.id == note_id).first()
    if note is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Default note not found")

    data = payload.model_dump(exclude_unset=True)
    if not data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "empty_update", "detail": "No field to update was provided."},
        )

    new_type = data.get("document_type", note.document_type)
    new_lang = data.get("language_code", note.language_code)
    if (new_type, new_lang) != (note.document_type, note.language_code):
        clash = (
            db.query(Defaultdocumentnotes)
            .filter(
                Defaultdocumentnotes.document_type == new_type,
                Defaultdocumentnotes.language_code == new_lang,
                Defaultdocumentnotes.id != note_id,
            )
            .first()
        )
        if clash is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "note_already_exists",
                    "detail": (
                        f"A default note already exists for document type '{new_type}' "
                        f"and language '{new_lang}'."
                    ),
                },
            )

    for field, value in data.items():
        setattr(note, field, value)
    note.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(note)
    return note


@router.delete("/default/{note_id}", status_code=status.HTTP_204_NO_CONTENT,
               dependencies=[Depends(require_module_write("notes"))],
               summary="Delete a default document note")
def delete_default_note_api(
    note_id: int,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    note = db.query(Defaultdocumentnotes).filter(Defaultdocumentnotes.id == note_id).first()
    if note is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Default note not found")
    db.delete(note)
    db.commit()
    return None


# --- Order-document notes --------------------------------------------------


@router.get("/order/{document_id}", response_model=OrderNoteRead,
            dependencies=[Depends(require_module_read("notes"))],
            summary="Read the note of an order document")
def get_order_note_api(
    document_id: str,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    note = (
        db.query(Commandedocumentnotes)
        .filter(Commandedocumentnotes.commande_document_id == document_id)
        .first()
    )
    if note is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order note not found")
    return note


@router.post("/order/{document_id}", response_model=OrderNoteRead,
             dependencies=[Depends(require_module_write("notes"))],
             summary="Create or replace the note of an order document")
def upsert_order_note_api(
    document_id: str,
    payload: OrderNoteCreate,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    now = datetime.utcnow()
    # ``commande_document_notes.commande_document_id`` is a foreign key on
    # ``client_documents``. Now that the engine enforces foreign keys, an
    # unknown document would surface as a 500 IntegrityError; it is a client
    # error, so it is reported as 404 before the insert.
    document_exists = (
        db.query(ClientDocument.document_id)
        .filter(ClientDocument.document_id == document_id)
        .first()
    )
    if document_exists is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Order document '{document_id}' not found",
        )
    note = (
        db.query(Commandedocumentnotes)
        .filter(Commandedocumentnotes.commande_document_id == document_id)
        .first()
    )
    if note is None:
        note = Commandedocumentnotes(
            commande_document_id=document_id,
            note_content=payload.note_content,
            language_code=payload.language_code,
            created_at=now,
            updated_at=now,
        )
        db.add(note)
    else:
        note.note_content = payload.note_content
        if payload.language_code is not None:
            note.language_code = payload.language_code
        note.updated_at = now
    db.commit()
    db.refresh(note)
    return note


@router.delete("/order/{document_id}", status_code=status.HTTP_204_NO_CONTENT,
               dependencies=[Depends(require_module_write("notes"))],
               summary="Delete the note of an order document")
def delete_order_note_api(
    document_id: str,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    note = (
        db.query(Commandedocumentnotes)
        .filter(Commandedocumentnotes.commande_document_id == document_id)
        .first()
    )
    if note is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order note not found")
    db.delete(note)
    db.commit()
    return None
