"""
CRUD of the proforma invoices (``proforma_invoices`` / ``proforma_invoice_items``).

Why this file was rewritten
---------------------------
It imported its models from ``app.api.models``:

    from app.api.models import ProformaInvoiceBase as ProformaInvoice, ...

``app.api.models`` holds **Pydantic** schemas, not SQLAlchemy models. Every
function therefore operated on a Pydantic class: ``db.query(ProformaInvoice)``
raised, ``ProformaInvoice(**data)`` built a schema object that SQLAlchemy could
not persist, and the two aggregate helpers (used by the statistics module)
failed on the same import. The module had never been able to run.

It now uses the real mapped classes from ``app.models.db.misc`` and generates
the primary keys itself: ``ProformaInvoice.id`` and ``ProformaInvoiceItem.id``
are ``String`` primary keys **without** a default, so an INSERT that omits them
sends ``NULL`` and SQLite rejects the row.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, List, Optional

from sqlalchemy import func, text
from sqlalchemy.orm import Session, selectinload

from app.models.db.misc.proforma_invoice_items import ProformaInvoiceItem
from app.models.db.misc.proforma_invoices import (
    ProformaInvoice,
    ProformaInvoiceStatusEnum,
)

logger = logging.getLogger(__name__)


def _coerce_status(value: Any) -> Optional[ProformaInvoiceStatusEnum]:
    """Accepts an enum, its name ('DRAFT') or its value ('draft')."""
    if value is None:
        return None
    if isinstance(value, ProformaInvoiceStatusEnum):
        return value
    if isinstance(value, str):
        raw = value.strip()
        try:
            return ProformaInvoiceStatusEnum[raw.upper()]
        except KeyError:
            pass
        try:
            return ProformaInvoiceStatusEnum(raw.lower())
        except ValueError:
            return None
    return None


# --- ProformaInvoice CRUD ---

def create_proforma_invoice(
    db: Session,
    proforma_data: Dict[str, Any],
    items_data: List[Dict[str, Any]],
) -> ProformaInvoice:
    """
    Creates a proforma invoice and its items in one transaction.

    ``proforma_data`` must carry the invoice fields; ``items_data`` is a list of
    item dicts. Missing primary keys are generated here.
    """
    payload = dict(proforma_data)

    status = _coerce_status(payload.get("status"))
    payload["status"] = status or ProformaInvoiceStatusEnum.DRAFT

    if not payload.get("id"):
        payload["id"] = str(uuid.uuid4())
    if not payload.get("proforma_invoice_number"):
        payload["proforma_invoice_number"] = f"PI-{uuid.uuid4().hex[:8].upper()}"

    invoice = ProformaInvoice(**payload)

    for item_data in items_data:
        item_payload = dict(item_data)
        item_payload.pop("proforma_invoice_id", None)
        item_payload.pop("id", None)
        item_payload["id"] = str(uuid.uuid4())
        invoice.items.append(ProformaInvoiceItem(**item_payload))

    try:
        db.add(invoice)
        db.commit()
        db.refresh(invoice)
        return invoice
    except Exception:
        db.rollback()
        logger.exception("Failed to create proforma invoice")
        raise


def get_proforma_invoice_by_id(
    db: Session, proforma_invoice_id: str
) -> Optional[ProformaInvoice]:
    """Fetches one proforma invoice with its items and their products."""
    return (
        db.query(ProformaInvoice)
        .options(
            selectinload(ProformaInvoice.items).selectinload(ProformaInvoiceItem.product),
            selectinload(ProformaInvoice.client),
            selectinload(ProformaInvoice.project),
            selectinload(ProformaInvoice.company),
        )
        .filter(ProformaInvoice.id == proforma_invoice_id)
        .first()
    )


def get_proforma_invoice_by_number(
    db: Session, proforma_invoice_number: str
) -> Optional[ProformaInvoice]:
    """Fetches one proforma invoice by its business number."""
    return (
        db.query(ProformaInvoice)
        .options(selectinload(ProformaInvoice.items))
        .filter(ProformaInvoice.proforma_invoice_number == proforma_invoice_number)
        .first()
    )


def list_proforma_invoices(
    db: Session,
    client_id: Optional[str] = None,
    project_id: Optional[str] = None,
    company_id: Optional[str] = None,
    status: Optional[ProformaInvoiceStatusEnum] = None,
    status_str: Optional[str] = None,
    skip: int = 0,
    limit: int = 100,
) -> List[ProformaInvoice]:
    """
    Lists proforma invoices, newest first.

    Filters are applied in SQL (``WHERE``) and pagination in ``LIMIT/OFFSET``,
    so the database does the work instead of the caller filtering a full table.
    """
    query = (
        db.query(ProformaInvoice)
        .options(selectinload(ProformaInvoice.items))
        .order_by(ProformaInvoice.created_date.desc())
    )

    if client_id:
        query = query.filter(ProformaInvoice.client_id == client_id)
    if project_id:
        query = query.filter(ProformaInvoice.project_id == project_id)
    if company_id:
        query = query.filter(ProformaInvoice.company_id == company_id)

    final_status = status or _coerce_status(status_str)
    if final_status is not None:
        query = query.filter(ProformaInvoice.status == final_status)

    return query.offset(skip).limit(limit).all()


def count_proforma_invoices(
    db: Session,
    client_id: Optional[str] = None,
    project_id: Optional[str] = None,
    company_id: Optional[str] = None,
    status: Optional[ProformaInvoiceStatusEnum] = None,
) -> int:
    """Total number of invoices matching the same filters as the listing."""
    query = db.query(func.count(ProformaInvoice.id))
    if client_id:
        query = query.filter(ProformaInvoice.client_id == client_id)
    if project_id:
        query = query.filter(ProformaInvoice.project_id == project_id)
    if company_id:
        query = query.filter(ProformaInvoice.company_id == company_id)
    if status is not None:
        query = query.filter(ProformaInvoice.status == status)
    return int(query.scalar() or 0)


def update_proforma_invoice(
    db: Session, proforma_invoice_id: str, update_data: Dict[str, Any]
) -> Optional[ProformaInvoice]:
    """
    Updates the given fields of a proforma invoice.

    An unknown status is rejected (``ValueError``) instead of being silently
    dropped: a caller that sends a typo must learn about it.
    """
    invoice = get_proforma_invoice_by_id(db, proforma_invoice_id)
    if not invoice:
        return None

    payload = dict(update_data)
    if "status" in payload:
        coerced = _coerce_status(payload["status"])
        if coerced is None:
            raise ValueError(f"Invalid proforma status: {payload['status']!r}")
        payload["status"] = coerced

    for key, value in payload.items():
        if key == "items":
            continue
        if hasattr(invoice, key):
            setattr(invoice, key, value)

    try:
        db.commit()
        db.refresh(invoice)
        return invoice
    except Exception:
        db.rollback()
        logger.exception("Failed to update proforma invoice %s", proforma_invoice_id)
        raise


def delete_proforma_invoice(db: Session, proforma_invoice_id: str) -> bool:
    """
    Deletes a proforma invoice and its items.

    The items are deleted explicitly: SQLite only honours ``ON DELETE CASCADE``
    when the foreign-key pragma is enabled, which is not guaranteed here.
    """
    invoice = (
        db.query(ProformaInvoice)
        .options(selectinload(ProformaInvoice.items))
        .filter(ProformaInvoice.id == proforma_invoice_id)
        .first()
    )
    if not invoice:
        return False

    try:
        for item in list(invoice.items):
            db.delete(item)
        db.delete(invoice)
        db.commit()
        return True
    except Exception:
        db.rollback()
        logger.exception("Failed to delete proforma invoice %s", proforma_invoice_id)
        raise


# --- ProformaInvoiceItem CRUD ---

def create_proforma_invoice_item(
    db: Session, item_data: Dict[str, Any]
) -> ProformaInvoiceItem:
    """Creates a single item attached to an existing invoice."""
    if not item_data.get("proforma_invoice_id"):
        raise ValueError("proforma_invoice_id is required to create an item.")

    payload = dict(item_data)
    if not payload.get("id"):
        payload["id"] = str(uuid.uuid4())

    item = ProformaInvoiceItem(**payload)
    try:
        db.add(item)
        db.commit()
        db.refresh(item)
        return item
    except Exception:
        db.rollback()
        raise


def get_proforma_invoice_item_by_id(
    db: Session, item_id: str
) -> Optional[ProformaInvoiceItem]:
    return (
        db.query(ProformaInvoiceItem)
        .options(selectinload(ProformaInvoiceItem.product))
        .filter(ProformaInvoiceItem.id == item_id)
        .first()
    )


def update_proforma_invoice_item(
    db: Session, item_id: str, update_data: Dict[str, Any]
) -> Optional[ProformaInvoiceItem]:
    item = get_proforma_invoice_item_by_id(db, item_id)
    if not item:
        return None

    for key, value in update_data.items():
        if hasattr(item, key):
            setattr(item, key, value)

    try:
        db.commit()
        db.refresh(item)
        return item
    except Exception:
        db.rollback()
        raise


def delete_proforma_invoice_item(db: Session, item_id: str) -> bool:
    item = get_proforma_invoice_item_by_id(db, item_id)
    if not item:
        return False

    try:
        db.delete(item)
        db.commit()
        return True
    except Exception:
        db.rollback()
        raise


# --- Aggregates (statistics module) ---

def get_total_sales_amount_for_period(
    db: Session, start_date_iso: str, end_date_iso: str
) -> float:
    """
    Sum of the proforma totals created within the period.

    The raw SQL is wrapped in ``text()``: SQLAlchemy 2.x refuses a bare string
    in ``Session.execute``.
    """
    statement = text(
        """
        SELECT COALESCE(SUM(grand_total_amount), 0) AS total_sales
        FROM proforma_invoices
        WHERE created_date >= :start_date AND created_date <= :end_date
        """
    )
    try:
        row = db.execute(
            statement, {"start_date": start_date_iso, "end_date": end_date_iso}
        ).fetchone()
        return float(row[0]) if row and row[0] is not None else 0.0
    except Exception:
        logger.exception("DB error in get_total_sales_amount_for_period")
        return 0.0


def get_total_proforma_sales_for_country_id(db: Session, country_id: int) -> float:
    """Sum of the proforma totals of the clients of one country."""
    from app.models.db.clients.client import Client

    try:
        total = (
            db.query(func.sum(ProformaInvoice.grand_total_amount))
            .join(Client, ProformaInvoice.client_id == Client.client_id)
            .filter(Client.country_id == country_id)
            .filter(Client.is_deleted == False)  # noqa: E712 - SQL expression
            .scalar()
        )
        return float(total) if total is not None else 0.0
    except Exception:
        logger.exception(
            "DB error in get_total_proforma_sales_for_country_id (country_id=%s)",
            country_id,
        )
        return 0.0
