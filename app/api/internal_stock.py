"""
HTTP routes of the internal-stock module.

Routes
------
GET    /api/internal-stock            list (filters + SQL pagination)
POST   /api/internal-stock            create an item
GET    /api/internal-stock/{item_id}  read one item
PATCH  /api/internal-stock/{item_id}  update an item
DELETE /api/internal-stock/{item_id}  delete an item

Why this router exists
----------------------
The stock CRUD (``app.db.cruds.products.internal_stock_items_crud``) was
reachable only from the PyQt5 dialogs, and it speaks raw ``sqlite3``. The
atelier consumes and replenishes stock while it produces, so the listing has to
be available from the platform.

The listing is paginated **in SQL** and the total is a ``COUNT(*)`` on the same
predicate. Every route declares its access gate on the ``internal_stock``
policy.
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
from app.models.db.misc.internalstockitems import InternalStockItem
from app.security.access import require_module_read, require_module_write

router = APIRouter(
    prefix="/api/internal-stock",
    tags=["Internal stock"],
    responses={404: {"description": "Not found"}},
)


class StockItemCreate(BaseModel):
    item_name: str = Field(..., min_length=1, max_length=200)
    item_code: Optional[str] = Field(None, max_length=100)
    category: Optional[str] = Field(None, max_length=100)
    description: Optional[str] = None
    quantity: Optional[float] = Field(None, ge=0)
    unit_of_measure: Optional[str] = Field(None, max_length=50)


class StockItemUpdate(BaseModel):
    item_name: Optional[str] = Field(None, min_length=1, max_length=200)
    item_code: Optional[str] = Field(None, max_length=100)
    category: Optional[str] = Field(None, max_length=100)
    description: Optional[str] = None
    quantity: Optional[float] = Field(None, ge=0)
    unit_of_measure: Optional[str] = Field(None, max_length=50)


class StockItemRead(BaseModel):
    item_id: str
    item_name: str
    item_code: Optional[str] = None
    category: Optional[str] = None
    description: Optional[str] = None
    quantity: Optional[float] = None
    unit_of_measure: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class StockItemPage(BaseModel):
    items: list[StockItemRead]
    total: int
    count: int
    skip: int
    limit: int
    has_more: bool


def _stock_query(
    db: Session,
    *,
    search: Optional[str] = None,
    category: Optional[str] = None,
    item_code: Optional[str] = None,
):
    """Shared predicate of the stock listing and its count."""
    query = db.query(InternalStockItem)
    if category:
        query = query.filter(InternalStockItem.category == category)
    if item_code:
        query = query.filter(InternalStockItem.item_code == item_code)
    if search and not search.isspace():
        pattern = f"%{search.lower()}%"
        query = query.filter(
            or_(
                func.lower(InternalStockItem.item_name).like(pattern),
                func.lower(InternalStockItem.item_code).like(pattern),
                func.lower(InternalStockItem.description).like(pattern),
            )
        )
    return query


@router.get("", response_model=StockItemPage,
            dependencies=[Depends(require_module_read("internal_stock"))],
            summary="List internal stock items")
def list_stock_items_api(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    search: Optional[str] = Query(None, description="Case-insensitive match on name, code or description"),
    category: Optional[str] = Query(None, description="Exact category"),
    item_code: Optional[str] = Query(None, description="Exact item code"),
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    query = _stock_query(db, search=search, category=category, item_code=item_code)
    total = query.count()
    rows = query.order_by(InternalStockItem.item_name).offset(skip).limit(limit).all()
    return {
        "items": rows,
        "total": total,
        "count": len(rows),
        "skip": skip,
        "limit": limit,
        "has_more": skip + len(rows) < total,
    }


@router.post("", response_model=StockItemRead, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(require_module_write("internal_stock"))],
             summary="Create an internal stock item")
def create_stock_item_api(
    payload: StockItemCreate,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    import uuid

    if payload.item_code:
        clash = (
            db.query(InternalStockItem)
            .filter(InternalStockItem.item_code == payload.item_code)
            .first()
        )
        if clash is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "item_code_already_exists",
                    "detail": f"An item with code '{payload.item_code}' already exists.",
                },
            )

    now = datetime.utcnow()
    item = InternalStockItem(
        item_id=str(uuid.uuid4()),
        item_name=payload.item_name,
        item_code=payload.item_code,
        category=payload.category,
        description=payload.description,
        quantity=payload.quantity,
        unit_of_measure=payload.unit_of_measure,
        created_at=now,
        updated_at=now,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


@router.get("/{item_id}", response_model=StockItemRead,
            dependencies=[Depends(require_module_read("internal_stock"))],
            summary="Read an internal stock item")
def get_stock_item_api(
    item_id: str,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    item = db.query(InternalStockItem).filter(InternalStockItem.item_id == item_id).first()
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stock item not found")
    return item


@router.patch("/{item_id}", response_model=StockItemRead,
              dependencies=[Depends(require_module_write("internal_stock"))],
              summary="Update an internal stock item")
def update_stock_item_api(
    item_id: str,
    payload: StockItemUpdate,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    item = db.query(InternalStockItem).filter(InternalStockItem.item_id == item_id).first()
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stock item not found")

    data = payload.model_dump(exclude_unset=True)
    if not data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "empty_update", "detail": "No field to update was provided."},
        )

    new_code = data.get("item_code")
    if new_code and new_code != item.item_code:
        clash = (
            db.query(InternalStockItem)
            .filter(InternalStockItem.item_code == new_code, InternalStockItem.item_id != item_id)
            .first()
        )
        if clash is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "item_code_already_exists",
                    "detail": f"An item with code '{new_code}' already exists.",
                },
            )

    for field, value in data.items():
        setattr(item, field, value)
    item.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(item)
    return item


@router.delete("/{item_id}", status_code=status.HTTP_204_NO_CONTENT,
               dependencies=[Depends(require_module_write("internal_stock"))],
               summary="Delete an internal stock item")
def delete_stock_item_api(
    item_id: str,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    item = db.query(InternalStockItem).filter(InternalStockItem.item_id == item_id).first()
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stock item not found")
    db.delete(item)
    db.commit()
    return None
