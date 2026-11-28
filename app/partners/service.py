"""
Partner service — the business rules of the partner module.

The CRUD layer (``app.db.cruds.misc.partners_crud``) knows how to read and write
rows; this layer knows what a *valid* partner is and turns the CRUD's
``None`` / ``False`` / ``[]`` returns into typed domain errors, so the router can
answer with a real status code instead of a 500.

Why the module exists at all
----------------------------
The partner CRUD was reachable only from the PyQt5 dialogs: there was no partner
API at all. A B2B producer that subcontracts part of a project, or that buys
from a supplier, could not record that partner from the platform. This closes
that gap on the same pattern as the client module.

The service is additive: the desktop dialogs keep calling the CRUD directly, so
nothing that worked before changes behaviour.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from app.db.cruds.misc import partners_crud

from .errors import PartnerConflict, PartnerNotFound, PartnerValidationFailed
from .schemas import PartnerCategoryCreate, PartnerCreate, PartnerUpdate

# Columns the API is allowed to write. Anything else in a payload is ignored, so
# a caller cannot set ``created_at`` / ``updated_at`` directly.
_WRITABLE_FIELDS = {
    "partner_name",
    "partner_category_id",
    "contact_person_name",
    "email",
    "phone",
    "address",
    "website_url",
    "services_offered",
    "notes",
    "status",
    "collaboration_start_date",
    "collaboration_end_date",
    "partner_type",
}


def _to_dict(partner: Dict[str, Any]) -> Dict[str, Any]:
    """Normalises a CRUD row into the shape ``PartnerRead`` expects."""
    return {
        "partner_id": partner.get("partner_id"),
        "partner_name": partner.get("partner_name"),
        "partner_category_id": partner.get("partner_category_id"),
        "partner_category_name": partner.get("partner_category_name"),
        "contact_person_name": partner.get("contact_person_name"),
        "email": partner.get("email"),
        "phone": partner.get("phone"),
        "address": partner.get("address"),
        "website_url": partner.get("website_url"),
        "services_offered": partner.get("services_offered"),
        "notes": partner.get("notes"),
        "status": partner.get("status"),
        "collaboration_start_date": partner.get("collaboration_start_date"),
        "collaboration_end_date": partner.get("collaboration_end_date"),
        "partner_type": partner.get("partner_type"),
        "created_at": partner.get("created_at"),
        "updated_at": partner.get("updated_at"),
    }


def require_partner(partner_id: str) -> Dict[str, Any]:
    """Returns the partner row or raises ``PartnerNotFound``."""
    partner = partners_crud.get_partner_by_id(partner_id)
    if partner is None:
        raise PartnerNotFound(
            f"Partner '{partner_id}' not found.",
            context={"partner_id": partner_id},
        )
    return partner


def get_partner(partner_id: str) -> Dict[str, Any]:
    return _to_dict(require_partner(partner_id))


def _validate_category(partner_category_id: Optional[int]) -> None:
    """
    A partner may only be attached to a category that exists.

    The column is a plain ``INTEGER`` with a foreign key, and SQLite does not
    enforce foreign keys unless the PRAGMA is on for the connection, so an
    unknown id used to be accepted silently and the partner then showed up in no
    category at all.
    """
    if partner_category_id is None:
        return
    if partners_crud.get_partner_category_by_id(partner_category_id) is None:
        raise PartnerValidationFailed(
            f"Partner category '{partner_category_id}' does not exist.",
            code="unknown_partner_category",
            context={"partner_category_id": partner_category_id},
        )


def _validate_email_unique(email: Optional[str], *, exclude_partner_id: Optional[str] = None) -> None:
    """
    Two partners sharing an email address makes the "find the partner by email"
    path ambiguous. The database has no unique constraint on it, so the rule is
    enforced here.
    """
    if not email:
        return
    existing = partners_crud.get_partner_by_email(email)
    if existing is not None and existing.get("partner_id") != exclude_partner_id:
        raise PartnerConflict(
            f"A partner with the email '{email}' already exists.",
            code="duplicate_partner_email",
            context={"email": email, "partner_id": existing.get("partner_id")},
        )


def create_partner(payload: PartnerCreate) -> Dict[str, Any]:
    """Registers a partner."""
    _validate_category(payload.partner_category_id)
    _validate_email_unique(payload.email)

    data = payload.model_dump(exclude_none=True)
    partner_id = partners_crud.add_partner(data)
    if not partner_id:
        raise PartnerValidationFailed(
            "Failed to create the partner. Check the required fields and the "
            "uniqueness of the email address.",
            code="partner_creation_failed",
        )
    return get_partner(partner_id)


def update_partner(partner_id: str, payload: PartnerUpdate) -> Dict[str, Any]:
    """Partial update. Only the provided, writable fields are written."""
    require_partner(partner_id)

    data = {
        key: value
        for key, value in payload.model_dump(exclude_unset=True).items()
        if key in _WRITABLE_FIELDS
    }
    if not data:
        # Nothing to do: return the current state rather than a 400, so a client
        # that re-sends an unchanged form is not punished.
        return get_partner(partner_id)

    if "partner_category_id" in data:
        _validate_category(data["partner_category_id"])
    if "email" in data:
        _validate_email_unique(data["email"], exclude_partner_id=partner_id)

    updated = partners_crud.update_partner(partner_id, data)
    if not updated:
        raise PartnerValidationFailed(
            "Failed to update the partner.",
            code="partner_update_failed",
        )
    return get_partner(partner_id)


def delete_partner(partner_id: str) -> Dict[str, Any]:
    """
    Deletes a partner.

    Unlike clients, partners are hard-deleted: the schema has no ``is_deleted``
    column, and the dependent rows (contacts, documents, interactions) are
    declared ``ON DELETE CASCADE``. The cascade is applied explicitly here
    because SQLite only honours it when the foreign-key PRAGMA is on for the
    connection, which is not guaranteed for every caller.
    """
    require_partner(partner_id)

    partners_crud.delete_contacts_for_partner(partner_id)
    for document in partners_crud.get_documents_for_partner(partner_id):
        partners_crud.delete_partner_document(document["document_id"])
    for interaction in partners_crud.get_interactions_for_partner(partner_id):
        partners_crud.delete_partner_interaction(interaction["interaction_id"])

    deleted = partners_crud.delete_partner(partner_id)
    if not deleted:
        raise PartnerValidationFailed(
            "Failed to delete the partner.",
            code="partner_deletion_failed",
        )
    return {"partner_id": partner_id, "deleted": True}


def list_partners(
    *,
    skip: int = 0,
    limit: int = 100,
    search: Optional[str] = None,
    category_id: Optional[int] = None,
    status: Optional[str] = None,
    partner_type: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], int]:
    """
    Lists partners with the filters and the pagination applied **in SQL**.

    Returns ``(rows, total)`` where ``total`` counts every matching row before
    pagination, so the caller can build a real page object.
    """
    filters: Dict[str, Any] = {}
    if search:
        filters["name"] = search
    if category_id is not None:
        filters["partner_category_id"] = category_id
    if status:
        filters["status"] = status
    if partner_type:
        filters["partner_type"] = partner_type

    rows = partners_crud.list_partners_paginated(filters=filters or None, limit=limit, offset=skip)
    total = partners_crud.count_partners(filters=filters or None)
    return [_to_dict(row) for row in rows], total


def search_partners(query_text: str, *, limit: int = 10) -> List[Dict[str, Any]]:
    """Lightweight name search, used by the partner pickers."""
    rows = partners_crud.get_all_partners(filters={"name": query_text})
    return [_to_dict(row) for row in rows[:limit]]


# --- Categories -------------------------------------------------------------

def list_categories() -> List[Dict[str, Any]]:
    return partners_crud.get_all_partner_categories()


def create_category(payload: PartnerCategoryCreate) -> Dict[str, Any]:
    """
    Creates a category, or returns the existing one with the same name.

    ``add_partner_category`` already reuses an existing category rather than
    duplicating it, so this is idempotent by design.
    """
    category_id = partners_crud.add_partner_category(
        payload.category_name, description=payload.description
    )
    if category_id is None:
        raise PartnerValidationFailed(
            "Failed to create the partner category.",
            code="partner_category_creation_failed",
        )
    category = partners_crud.get_partner_category_by_id(category_id)
    if category is None:  # pragma: no cover - the row was just written
        raise PartnerNotFound(
            f"Partner category '{category_id}' not found after creation.",
            context={"partner_category_id": category_id},
        )
    return category


def delete_category(category_id: int) -> Dict[str, Any]:
    if partners_crud.get_partner_category_by_id(category_id) is None:
        raise PartnerNotFound(
            f"Partner category '{category_id}' not found.",
            context={"partner_category_id": category_id},
        )
    # A category still attached to a partner cannot be removed: the foreign key
    # refuses it. The CRUD swallows the sqlite error and returns False, which
    # used to surface as a generic 422; the real reason is a conflict, so it is
    # reported as one.
    in_use = partners_crud.get_all_partners(filters={"partner_category_id": category_id})
    if in_use:
        raise PartnerConflict(
            f"Partner category '{category_id}' is still used by "
            f"{len(in_use)} partner(s) and cannot be deleted.",
            code="partner_category_in_use",
            context={"partner_category_id": category_id, "partner_count": len(in_use)},
        )
    deleted = partners_crud.delete_partner_category(category_id)
    if not deleted:
        raise PartnerValidationFailed(
            "Failed to delete the partner category.",
            code="partner_category_deletion_failed",
        )
    return {"partner_category_id": category_id, "deleted": True}


__all__ = [
    "require_partner",
    "get_partner",
    "create_partner",
    "update_partner",
    "delete_partner",
    "list_partners",
    "search_partners",
    "list_categories",
    "create_category",
    "delete_category",
]
