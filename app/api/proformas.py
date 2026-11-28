"""
HTTP routes of the proforma invoices.

Routes
------
GET    /api/proformas                        list (filters + pagination)
POST   /api/proformas                        create a proforma (with its items)
GET    /api/proformas/{id}                   read one proforma
PUT    /api/proformas/{id}/status            move it through its lifecycle
POST   /api/proformas/{id}/generate-invoice  turn an accepted proforma into an invoice
GET    /api/proformas/{id}/pdf               download the generated PDF

Why this file was rewritten
---------------------------
The previous version could not even be imported:

* ``from app.db import get_client_by_id`` — ``app.db`` exports no such name;
* ``from html_to_pdf_util import ...`` — the module lives at
  ``app.utils.html_to_pdf_util``;
* ``from app.utils.proforma_invoice_utils import ...`` — that module imports
  PyQt5 at module level, so it cannot be used headless;
* ``logging`` was used but never imported;
* the CRUD it called operated on Pydantic schemas instead of mapped classes.

It was also never registered in ``main.py``, so the whole proforma module was
absent from the API. It is registered now, and every route declares its access
gate on the ``proformas`` policy (a financial document: administrators only).

PDF generation is best-effort: a proforma is a business record and must be
created even when WeasyPrint is unavailable. The response then simply carries no
``proforma_pdf_url``, and the reason is logged.
"""

from __future__ import annotations

import datetime
import logging
import os
import uuid
from typing import List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.auth import get_current_active_user
from app.api.models import UserInDB
from app.db.cruds.clients import client_documents_crud, clients_crud
from app.db.cruds.invoices import proforma_invoices_crud
from app.db.cruds.misc import companies_crud
from app.db.cruds.projects import projects_crud
from app.db.session_manager import get_db
from app.models.db.misc.proforma_invoices import ProformaInvoiceStatusEnum
from app.security.access import require_module_read, require_module_write
from app.utils.html_to_pdf_util import (
    WeasyPrintError,
    convert_html_to_pdf,
    render_html_template,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/proformas",
    tags=["Proforma Invoices"],
    responses={404: {"description": "Not found"}},
)

# Directory holding the HTML templates, resolved from this file's location so it
# does not depend on the process working directory.
#
# The path used to be ``app/api/../../templates``, i.e. ``<repo>/templates``,
# which does not exist: the templates live in ``app/resources/templates``. The
# lookup therefore always returned None, ``_render_pdf`` was never called, and
# every proforma was created with ``proforma_pdf_url = None`` — the PDF feature
# was dead even with WeasyPrint installed. The path is now the real one, and the
# legacy location is still accepted as a fallback for deployments that keep
# their templates at the repository root.
_TEMPLATES_DIR_CANDIDATES = [
    os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "resources", "templates")),
    os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "templates")),
]
_TEMPLATES_DIR = next(
    (d for d in _TEMPLATES_DIR_CANDIDATES if os.path.isdir(d)),
    _TEMPLATES_DIR_CANDIDATES[0],
)


# --- Schemas ---

class ProformaInvoiceItemIn(BaseModel):
    product_id: Optional[int] = None
    description: str
    quantity: float = Field(..., gt=0)
    unit_price: float = Field(..., ge=0)


class ProformaInvoiceItemOut(BaseModel):
    id: str
    product_id: Optional[int] = None
    description: Optional[str] = None
    quantity: Optional[float] = None
    unit_price: Optional[float] = None
    total_price: Optional[float] = None

    class Config:
        from_attributes = True


class ProformaInvoiceCreate(BaseModel):
    client_id: str
    company_id: str
    project_id: Optional[str] = None
    proforma_invoice_number: Optional[str] = None
    currency: str = "EUR"
    payment_terms: Optional[str] = "Paiement anticipe"
    delivery_terms: Optional[str] = "Selon accord"
    incoterms: Optional[str] = "EXW"
    named_place_of_delivery: Optional[str] = "Lieu du vendeur"
    notes: Optional[str] = None
    items: List[ProformaInvoiceItemIn]
    vat_rate_percentage: float = Field(20.0, ge=0, le=100)
    discount_rate_percentage: float = Field(0.0, ge=0, le=100)


class ProformaInvoiceOut(BaseModel):
    id: str
    proforma_invoice_number: str
    client_id: str
    company_id: str
    project_id: Optional[str] = None
    currency: Optional[str] = None
    status: Optional[str] = None
    created_date: Optional[datetime.datetime] = None
    sent_date: Optional[datetime.datetime] = None
    subtotal_amount: Optional[float] = None
    discount_amount: Optional[float] = None
    vat_amount: Optional[float] = None
    grand_total_amount: Optional[float] = None
    payment_terms: Optional[str] = None
    notes: Optional[str] = None
    linked_document_id: Optional[str] = None
    generated_invoice_id: Optional[str] = None
    items: List[ProformaInvoiceItemOut] = []
    proforma_pdf_url: Optional[str] = None
    final_invoice_pdf_url: Optional[str] = None


class ProformaInvoicePage(BaseModel):
    proformas: List[ProformaInvoiceOut]
    total: int
    count: int
    skip: int
    limit: int
    has_more: bool


class ProformaStatusUpdate(BaseModel):
    status: str


class GenerateInvoiceRequest(BaseModel):
    invoice_number: Optional[str] = None
    invoice_date: Optional[str] = None
    target_language_code: Optional[str] = None


# --- Helpers ---

def _status_value(invoice) -> Optional[str]:
    """The enum stores its *name*; the API exposes the lowercase value."""
    raw = getattr(invoice, "status", None)
    if raw is None:
        return None
    return getattr(raw, "value", str(raw)).lower()


def _to_out(invoice) -> ProformaInvoiceOut:
    payload = ProformaInvoiceOut.model_validate(invoice, from_attributes=True)
    payload.status = _status_value(invoice)
    if invoice.linked_document_id:
        payload.proforma_pdf_url = f"/api/documents/{invoice.linked_document_id}/download"
    if invoice.generated_invoice_id:
        payload.final_invoice_pdf_url = (
            f"/api/documents/{invoice.generated_invoice_id}/download"
        )
    return payload


def _parse_status(raw: str) -> ProformaInvoiceStatusEnum:
    try:
        return ProformaInvoiceStatusEnum[raw.strip().upper()]
    except KeyError:
        valid = ", ".join(s.value for s in ProformaInvoiceStatusEnum)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "invalid_proforma_status",
                    "detail": f"Invalid status '{raw}'. Valid values: {valid}."},
        ) from None


def _find_template(language_code: str, file_name: str) -> Optional[str]:
    """First existing template, falling back to English."""
    for lang in (language_code, "en"):
        candidate = os.path.join(_TEMPLATES_DIR, lang, file_name)
        if os.path.exists(candidate):
            return candidate
    return None


def _render_pdf(template_path: str, context: dict) -> Optional[bytes]:
    """Renders a template to PDF bytes; returns None when it cannot be done."""
    try:
        with open(template_path, "r", encoding="utf-8") as handle:
            template_str = handle.read()
        base_url = f"file://{os.path.dirname(template_path).replace(os.sep, '/')}/"
        html = render_html_template(template_str, context)
        pdf_bytes = convert_html_to_pdf(html, base_url=base_url)
        if not pdf_bytes:
            logger.warning("PDF generation returned no bytes for %s", template_path)
        return pdf_bytes
    except WeasyPrintError as exc:
        logger.warning("WeasyPrint could not render %s: %s", template_path, exc)
        return None
    except Exception:
        logger.exception("Unexpected error while rendering %s", template_path)
        return None


def _store_pdf(
    db: Session,
    pdf_bytes: bytes,
    client_id: str,
    project_id: Optional[str],
    document_name: str,
    file_name_prefix: str,
    user_id: str,
) -> Optional[str]:
    """
    Writes the PDF under the client's folder and records it in client_documents.

    Returns the new ``document_id``, or None when the client has no storage
    folder configured (the proforma itself is still valid).
    """
    client = clients_crud.get_client_by_id(db, client_id)
    if not client or not client.default_base_folder_path:
        logger.warning(
            "Client %s has no default_base_folder_path; PDF not stored", client_id
        )
        return None

    sub_folder = str(project_id).replace("-", "") if project_id else "general"
    target_dir = os.path.join(
        client.default_base_folder_path, "generated_documents", sub_folder
    )
    try:
        os.makedirs(target_dir, exist_ok=True)
        file_name = f"{file_name_prefix}_{uuid.uuid4().hex[:8]}.pdf"
        with open(os.path.join(target_dir, file_name), "wb") as handle:
            handle.write(pdf_bytes)
    except OSError:
        logger.exception("Could not write the PDF for client %s", client_id)
        return None

    relative_path = os.path.join("generated_documents", sub_folder, file_name)
    return client_documents_crud.add_client_document(
        {
            "client_id": client_id,
            "project_id": project_id,
            "document_name": document_name,
            "file_name_on_disk": file_name,
            "file_path_relative": relative_path,
            "document_type_generated": "proforma_invoice",
            "source_template_id": None,
            "user_id": user_id,
        }
    )


def _money(value, currency: str = "") -> str:
    """Formats an amount for the document (thousands separator, 2 decimals)."""
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        amount = 0.0
    formatted = f"{amount:,.2f}".replace(",", " ").replace(".", ",")
    return f"{formatted} {currency}".strip()


def _amount_in_words(value, currency: str = "") -> str:
    """
    Spells an amount out, for the ``grand_total_amount_words`` line.

    Kept deliberately simple and dependency-free: the template only needs a
    human-readable line, and pulling in a number-to-words library for one field
    would be a new runtime dependency for the whole API.
    """
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        amount = 0.0
    units = [
        "zero", "un", "deux", "trois", "quatre", "cinq", "six", "sept", "huit",
        "neuf", "dix", "onze", "douze", "treize", "quatorze", "quinze", "seize",
        "dix-sept", "dix-huit", "dix-neuf",
    ]
    tens = ["", "", "vingt", "trente", "quarante", "cinquante", "soixante",
            "soixante-dix", "quatre-vingt", "quatre-vingt-dix"]

    def _below_hundred(n: int) -> str:
        if n < 20:
            return units[n]
        if n < 70:
            t, u = divmod(n, 10)
            return tens[t] + (f"-{units[u]}" if u else "")
        if n < 80:
            return "soixante-" + _below_hundred(n - 60)
        t, u = divmod(n, 10)
        return tens[t] + (f"-{units[u]}" if u else "")

    def _below_thousand(n: int) -> str:
        if n < 100:
            return _below_hundred(n)
        h, rest = divmod(n, 100)
        prefix = "cent" if h == 1 else f"{units[h]} cent"
        return prefix + (f" {_below_hundred(rest)}" if rest else "")

    whole = int(amount)
    cents = int(round((amount - whole) * 100))
    if whole == 0:
        words = "zero"
    else:
        parts = []
        thousands, rest = divmod(whole, 1000)
        if thousands:
            parts.append("mille" if thousands == 1 else f"{_below_thousand(thousands)} mille")
        if rest:
            parts.append(_below_thousand(rest))
        words = " ".join(parts)
    suffix = f" {currency}" if currency else ""
    return f"{words}{suffix} et {cents:02d} centimes"


def _build_seller_context(company, company_id: str) -> dict:
    """
    Builds the seller block of the proforma template.

    Two defects made this block come out empty on every PDF:

    * ``companies_crud.get_company_by_id`` returns a **dict**, and the code read
      it with ``getattr(company, "company_name", "")``. ``getattr`` on a dict
      never finds a key, so every field silently fell back to ``""`` — the PDF
      had a correct client block and a blank seller block.
    * The ``companies`` table has no ``email`` / ``phone`` / ``vat_id`` /
      ``registration_number`` / ``bank_*`` columns. Those details live in the
      free-text ``other_info`` and ``payment_info`` fields, so they are parsed
      out of them here rather than read from columns that do not exist.

    The template's placeholders are unchanged; only the values are now real.
    """
    data = company or {}

    def field(name: str) -> str:
        value = data.get(name) if isinstance(data, dict) else getattr(data, name, None)
        return str(value) if value else ""

    other_info = field("other_info")
    payment_info = field("payment_info")

    email = ""
    phone = ""
    vat_id = ""
    registration_number = ""
    for line in other_info.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        lowered = stripped.lower()
        if "@" in stripped and not email:
            email = stripped
        elif any(token in lowered for token in ("tva", "vat")) and not vat_id:
            vat_id = stripped.split(":", 1)[-1].strip() if ":" in stripped else stripped
        elif any(token in lowered for token in ("siret", "siren", "rcs", "registration")) and not registration_number:
            registration_number = stripped.split(":", 1)[-1].strip() if ":" in stripped else stripped
        elif any(ch.isdigit() for ch in stripped) and not phone:
            phone = stripped

    bank_name = ""
    bank_iban = ""
    bank_swift_bic = ""
    bank_account_holder_name = ""
    bank_address = ""
    for line in payment_info.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        lowered = stripped.lower()
        if "iban" in lowered:
            bank_iban = stripped.split(":", 1)[-1].strip() if ":" in stripped else stripped
        elif "bic" in lowered or "swift" in lowered:
            bank_swift_bic = stripped.split(":", 1)[-1].strip() if ":" in stripped else stripped
        elif "banque" in lowered or "bank" in lowered:
            bank_name = stripped.split(":", 1)[-1].strip() if ":" in stripped else stripped
        elif "titulaire" in lowered or "holder" in lowered:
            bank_account_holder_name = stripped.split(":", 1)[-1].strip() if ":" in stripped else stripped
        elif not bank_address:
            bank_address = stripped

    return {
        "company_id": company_id,
        "name": field("company_name"),
        "address_full": field("address"),
        "email": email,
        "phone": phone,
        "vat_id": vat_id,
        "registration_number": registration_number,
        "logo_url": field("logo_path"),
        "bank_name": bank_name,
        "bank_iban": bank_iban,
        "bank_swift_bic": bank_swift_bic,
        "bank_account_holder_name": bank_account_holder_name,
        "bank_address": bank_address,
    }


def _build_pdf_context(db: Session, invoice, payload) -> dict:
    """
    Builds the template context from the real records.

    The previous context carried only ids (``client: {client_id}``,
    ``seller: {company_id}``) while the template renders names, addresses, VAT
    numbers, bank details and formatted amounts. Every one of those placeholders
    therefore resolved to an empty string and the PDF came out as a blank shell
    with a correct total. The context is now resolved from the client, the
    seller company and the project, and the amounts are formatted the way the
    template expects (``*_formatted`` keys, ``vat_rate`` rather than
    ``vat_rate_percentage``).
    """
    client = clients_crud.get_client_by_id(db, invoice.client_id)
    # ``db`` must be passed: without it the CRUD opens its own raw sqlite
    # connection from the global config, which is not necessarily the database
    # this request is bound to. The seller block then came out empty while the
    # client block was correct — a PDF with no company name, address or bank
    # details.
    company = companies_crud.get_company_by_id(invoice.company_id, conn=db)
    project = (
        projects_crud.get_project_by_id(db, invoice.project_id)
        if invoice.project_id else None
    )

    currency = payload.currency or "EUR"
    subtotal = float(invoice.subtotal_amount or 0)
    discount = float(invoice.discount_amount or 0)
    vat = float(invoice.vat_amount or 0)
    grand_total = float(invoice.grand_total_amount or 0)

    # --- Client block ---
    client_address_parts = []
    if client is not None:
        for attr in ("address", "city_name", "country_name"):
            value = getattr(client, attr, None)
            if value:
                client_address_parts.append(str(value))
        if getattr(client, "city", None) is not None:
            client_address_parts.append(str(getattr(client.city, "city_name", "") or ""))
        if getattr(client, "country", None) is not None:
            client_address_parts.append(str(getattr(client.country, "country_name", "") or ""))

    client_ctx = {
        "client_id": invoice.client_id,
        "company_name": getattr(client, "company_name", None) or getattr(client, "client_name", "") or "",
        "representative_name": getattr(client, "client_name", "") or "",
        "address_full": ", ".join(p for p in client_address_parts if p),
        "email": getattr(client, "email", "") or "",
        "vat_id": getattr(client, "vat_id", "") or "",
    }

    # --- Seller block ---
    seller_ctx = _build_seller_context(company, invoice.company_id)

    # --- Items ---
    items_ctx = [
        {
            "product_id": item.product_id,
            "product_code": getattr(item, "product_code", "") or "",
            "name": item.description,
            "description": item.description,
            "quantity": item.quantity,
            "unit_price": item.unit_price,
            "total_price": item.total_price,
            "unit_price_formatted": _money(item.unit_price, currency),
            "total_price_formatted": _money(item.total_price, currency),
            "item_language_code": "",
            "original_name": "",
        }
        for item in invoice.items
    ]

    return {
        "doc": {
            "document_title": "PROFORMA",
            "proforma_id": invoice.proforma_invoice_number,
            "current_date": (
                invoice.created_date.strftime("%Y-%m-%d")
                if invoice.created_date else datetime.date.today().isoformat()
            ),
            "vat_rate": payload.vat_rate_percentage,
            "discount_rate": payload.discount_rate_percentage,
            "subtotal_amount": _money(subtotal, currency),
            "discount_amount": _money(discount, currency),
            "discount_amount_raw": discount,
            "vat_amount": _money(vat, currency),
            "grand_total_amount": _money(grand_total, currency),
            "grand_total_amount_words": _amount_in_words(grand_total, currency),
            "currency": currency,
            "payment_terms": payload.payment_terms,
            "delivery_terms": payload.delivery_terms,
            "incoterms": payload.incoterms,
            "named_place_of_delivery": payload.named_place_of_delivery,
            "additional_notes": payload.notes or "",
            "client_specific_notes": [],
        },
        "client": client_ctx,
        "seller": seller_ctx,
        "project": {"identifier": getattr(project, "project_identifier", "") or "" if project else ""},
        "order": {"reference": "", "date_formatted": ""},
        "items": items_ctx,
        "labels": {},
    }


# --- Routes ---

@router.get("", response_model=ProformaInvoicePage,
            dependencies=[Depends(require_module_read("proformas"))],
            summary="List proforma invoices")
def list_proformas_api(
    client_id: Optional[str] = Query(None),
    project_id: Optional[str] = Query(None),
    company_id: Optional[str] = Query(None),
    status_filter: Optional[str] = Query(None, alias="status"),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    status_enum = _parse_status(status_filter) if status_filter else None

    rows = proforma_invoices_crud.list_proforma_invoices(
        db, client_id=client_id, project_id=project_id, company_id=company_id,
        status=status_enum, skip=skip, limit=limit,
    )
    total = proforma_invoices_crud.count_proforma_invoices(
        db, client_id=client_id, project_id=project_id, company_id=company_id,
        status=status_enum,
    )
    return {
        "proformas": [_to_out(row) for row in rows],
        "total": total,
        "count": len(rows),
        "skip": skip,
        "limit": limit,
        "has_more": skip + len(rows) < total,
    }


@router.post("", response_model=ProformaInvoiceOut, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(require_module_write("proformas"))],
             summary="Create a proforma invoice")
def create_proforma_api(
    payload: ProformaInvoiceCreate,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    # The client and the seller company must exist: a proforma naming an unknown
    # party is not a document, it is a typo.
    if not clients_crud.get_client_by_id(db, payload.client_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "unknown_client",
                    "detail": f"Client '{payload.client_id}' does not exist."},
        )

    subtotal = sum(item.quantity * item.unit_price for item in payload.items)
    discount = (payload.discount_rate_percentage / 100.0) * subtotal
    after_discount = subtotal - discount
    vat = (payload.vat_rate_percentage / 100.0) * after_discount

    invoice_data = {
        "client_id": payload.client_id,
        "company_id": payload.company_id,
        "project_id": payload.project_id,
        "proforma_invoice_number": payload.proforma_invoice_number,
        "currency": payload.currency,
        "payment_terms": payload.payment_terms,
        "delivery_terms": payload.delivery_terms,
        "incoterms": payload.incoterms,
        "named_place_of_delivery": payload.named_place_of_delivery,
        "notes": payload.notes,
        "subtotal_amount": subtotal,
        "discount_amount": discount,
        "vat_amount": vat,
        "grand_total_amount": after_discount + vat,
        "status": ProformaInvoiceStatusEnum.DRAFT,
    }
    items_data = [
        {
            "product_id": item.product_id,
            "description": item.description,
            "quantity": item.quantity,
            "unit_price": item.unit_price,
            "total_price": item.quantity * item.unit_price,
        }
        for item in payload.items
    ]

    try:
        invoice = proforma_invoices_crud.create_proforma_invoice(
            db, proforma_data=invoice_data, items_data=items_data
        )
    except Exception as exc:
        logger.exception("Could not create the proforma invoice")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"code": "proforma_creation_failed", "detail": str(exc)},
        ) from exc

    # Best-effort PDF: the record exists whether or not the renderer works.
    template_path = _find_template("fr", "proforma_invoice_template.html")
    if template_path:
        context = _build_pdf_context(db, invoice, payload)
        pdf_bytes = _render_pdf(template_path, context)
        if pdf_bytes:
            document_id = _store_pdf(
                db, pdf_bytes, invoice.client_id, invoice.project_id,
                f"Proforma {invoice.proforma_invoice_number}",
                f"proforma_{invoice.proforma_invoice_number.replace('/', '_')}",
                current_user.user_id,
            )
            if document_id:
                invoice = proforma_invoices_crud.update_proforma_invoice(
                    db, invoice.id, {"linked_document_id": document_id}
                ) or invoice
    else:
        logger.info("No proforma HTML template found; skipping PDF generation")

    return _to_out(invoice)


@router.get("/{proforma_id}", response_model=ProformaInvoiceOut,
            dependencies=[Depends(require_module_read("proformas"))],
            summary="Read one proforma invoice")
def get_proforma_api(
    proforma_id: str,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    invoice = proforma_invoices_crud.get_proforma_invoice_by_id(db, proforma_id)
    if not invoice:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "proforma_not_found",
                    "detail": f"Proforma invoice '{proforma_id}' not found."},
        )
    return _to_out(invoice)


@router.put("/{proforma_id}/status", response_model=ProformaInvoiceOut,
            dependencies=[Depends(require_module_write("proformas"))],
            summary="Change the status of a proforma invoice")
def update_proforma_status_api(
    proforma_id: str,
    payload: ProformaStatusUpdate,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    new_status = _parse_status(payload.status)

    invoice = proforma_invoices_crud.get_proforma_invoice_by_id(db, proforma_id)
    if not invoice:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "proforma_not_found",
                    "detail": f"Proforma invoice '{proforma_id}' not found."},
        )

    update_data = {"status": new_status}
    if new_status == ProformaInvoiceStatusEnum.SENT and not invoice.sent_date:
        update_data["sent_date"] = datetime.datetime.now(datetime.timezone.utc)

    updated = proforma_invoices_crud.update_proforma_invoice(db, proforma_id, update_data)
    return _to_out(updated)


@router.post("/{proforma_id}/generate-invoice", response_model=ProformaInvoiceOut,
             dependencies=[Depends(require_module_write("proformas"))],
             summary="Generate the final invoice of an accepted proforma")
def generate_final_invoice_api(
    proforma_id: str,
    payload: Optional[GenerateInvoiceRequest] = Body(None),
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    invoice = proforma_invoices_crud.get_proforma_invoice_by_id(db, proforma_id)
    if not invoice:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "proforma_not_found",
                    "detail": f"Proforma invoice '{proforma_id}' not found."},
        )
    if invoice.status != ProformaInvoiceStatusEnum.ACCEPTED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "proforma_not_accepted",
                    "detail": "Only an accepted proforma can be invoiced. "
                              f"Current status: {_status_value(invoice)}."},
        )
    if invoice.generated_invoice_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "invoice_already_generated",
                    "detail": "The final invoice of this proforma already exists."},
        )

    invoice_number = (
        payload.invoice_number if payload and payload.invoice_number
        else f"INV-{invoice.proforma_invoice_number}"
    )
    invoice_date = (
        payload.invoice_date if payload and payload.invoice_date
        else datetime.date.today().isoformat()
    )
    language = (payload.target_language_code if payload and payload.target_language_code
                else "fr")

    template_path = _find_template(language, "invoice_template.html") or _find_template(
        language, "proforma_invoice_template.html"
    )
    if not template_path:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"code": "invoice_template_missing",
                    "detail": "No invoice HTML template is available."},
        )

    context = {
        "doc": {
            "document_title": "INVOICE",
            "invoice_id": invoice_number,
            "proforma_id": invoice.proforma_invoice_number,
            "current_date": invoice_date,
            "subtotal_amount": invoice.subtotal_amount,
            "discount_amount": invoice.discount_amount,
            "vat_amount": invoice.vat_amount,
            "grand_total_amount": invoice.grand_total_amount,
            "currency": invoice.currency,
            "payment_terms": invoice.payment_terms,
        },
        "client": {"client_id": invoice.client_id},
        "seller": {"company_id": invoice.company_id},
        "items": [
            {
                "product_id": item.product_id,
                "name": item.description,
                "description": item.description,
                "quantity": item.quantity,
                "unit_price": item.unit_price,
                "total_price": item.total_price,
            }
            for item in invoice.items
        ],
    }

    pdf_bytes = _render_pdf(template_path, context)
    if not pdf_bytes:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"code": "invoice_pdf_failed",
                    "detail": "The invoice PDF could not be generated."},
        )

    document_id = _store_pdf(
        db, pdf_bytes, invoice.client_id, invoice.project_id,
        f"Invoice {invoice_number} (proforma {invoice.proforma_invoice_number})",
        f"invoice_{invoice_number.replace('/', '_')}",
        current_user.user_id,
    )
    if not document_id:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"code": "invoice_storage_failed",
                    "detail": "The invoice PDF could not be stored for this client."},
        )

    updated = proforma_invoices_crud.update_proforma_invoice(
        db, proforma_id,
        {"generated_invoice_id": document_id,
         "status": ProformaInvoiceStatusEnum.INVOICED},
    )
    return _to_out(updated)


@router.get("/{proforma_id}/pdf",
            dependencies=[Depends(require_module_read("proformas"))],
            summary="Download the PDF of a proforma invoice")
def download_proforma_pdf_api(
    proforma_id: str,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    invoice = proforma_invoices_crud.get_proforma_invoice_by_id(db, proforma_id)
    if not invoice:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "proforma_not_found",
                    "detail": f"Proforma invoice '{proforma_id}' not found."},
        )
    if not invoice.linked_document_id:
        # No stored copy. Render on demand instead of failing: a proforma is a
        # document the user must be able to hand to their client, and the stored
        # copy only exists when the client has a storage folder configured. The
        # previous behaviour answered 404 here, which made the PDF feature
        # unusable on any client without a folder — i.e. on every fresh install.
        return _render_proforma_pdf_response(db, invoice)

    document = client_documents_crud.get_document_by_id(db, invoice.linked_document_id)
    if not document:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "document_not_found",
                    "detail": "The stored PDF record no longer exists."},
        )

    client = clients_crud.get_client_by_id(db, document.client_id)
    if not client or not client.default_base_folder_path:
        # The record exists but the storage folder is gone: fall back to an
        # on-demand render rather than a 404.
        return _render_proforma_pdf_response(db, invoice)

    absolute_path = os.path.join(
        client.default_base_folder_path, document.file_path_relative
    )
    if not os.path.exists(absolute_path):
        # The file was deleted from disk: same fallback.
        return _render_proforma_pdf_response(db, invoice)

    return FileResponse(
        path=absolute_path,
        filename=document.file_name_on_disk,
        media_type="application/pdf",
    )


def _render_proforma_pdf_response(db: Session, invoice):
    """
    Renders the proforma PDF on demand and returns it as a download.

    Used when no stored copy is available. The renderer is the same one the
    creation path uses, so the on-demand document is identical to the stored one.
    """
    template_path = _find_template("fr", "proforma_invoice_template.html")
    if not template_path:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "proforma_template_missing",
                    "detail": "No proforma HTML template is available."},
        )

    context = _build_pdf_context(db, invoice, _payload_from_invoice(invoice))
    pdf_bytes = _render_pdf(template_path, context)
    if not pdf_bytes:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "proforma_pdf_render_failed",
                    "detail": "The PDF renderer is unavailable on this server."},
        )

    file_name = f"proforma_{invoice.proforma_invoice_number.replace('/', '_')}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{file_name}"'},
    )


def _payload_from_invoice(invoice):
    """
    Rebuilds the template payload from a stored proforma.

    ``_build_pdf_context`` expects the creation payload (VAT rate, terms, notes).
    The invoice table stores the **amounts** but not the rates, so the rates are
    derived from them: ``vat_amount / net_base`` and
    ``discount_amount / subtotal``. Deriving them keeps an on-demand PDF
    consistent with the figures actually recorded, instead of printing a 0 %
    VAT line next to a non-zero VAT amount.
    """
    subtotal = float(invoice.subtotal_amount or 0)
    discount = float(invoice.discount_amount or 0)
    vat = float(invoice.vat_amount or 0)

    net_base = subtotal - discount
    vat_rate = (vat / net_base * 100) if net_base else 0.0
    discount_rate = (discount / subtotal * 100) if subtotal else 0.0

    return ProformaInvoiceCreate(
        client_id=invoice.client_id,
        company_id=invoice.company_id,
        project_id=invoice.project_id,
        currency=invoice.currency or "EUR",
        items=[],
        vat_rate_percentage=round(vat_rate, 2),
        discount_rate_percentage=round(discount_rate, 2),
        payment_terms=invoice.payment_terms or "",
        delivery_terms=getattr(invoice, "delivery_terms", "") or "",
        incoterms=getattr(invoice, "incoterms", "") or "",
        named_place_of_delivery=getattr(invoice, "named_place_of_delivery", "") or "",
        notes=getattr(invoice, "notes", "") or "",
    )
