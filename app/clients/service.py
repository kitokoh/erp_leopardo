"""
Client service — the business rules of the client module.

The CRUD layer (``app.db.cruds.clients.clients_crud``) knows how to read and
write rows; this layer knows what a *valid* client is and turns the CRUD's
``{'success': False, 'error': ...}`` dictionaries into typed domain errors, so
the router can answer with a real status code instead of a 500.

Why the module exists at all
----------------------------
The production module accepts a ``client_id`` and validates it against the
client table. Until now there was no client API, so a B2B producer had no way to
register the customer whose project it just won: the only path was the desktop
GUI. These functions are the API-side equivalent of that GUI flow.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.db.cruds.clients import clients_crud
from app.db.cruds.clients.clients_crud import Client

from .errors import ClientConflict, ClientNotFound, ClientValidationFailed
from .schemas import ClientCreate, ClientUpdate

_CRUD = clients_crud.ClientsCRUD()

# Columns the API is allowed to write. Anything else in a payload is ignored,
# so a caller cannot set ``is_deleted`` or ``created_at`` directly.
_WRITABLE_FIELDS = {
    "client_name",
    "company_name",
    "primary_need_description",
    "project_identifier",
    "country_id",
    "city_id",
    "status_id",
    "selected_languages",
    "price",
    "notes",
    "category",
    "lead_source",
    "default_template_id",
}


def _to_dict(client: Client) -> Dict[str, Any]:
    """Serialises a Client row into the plain dict the API returns."""
    return {
        "client_id": client.client_id,
        "client_name": client.client_name,
        "company_name": client.company_name,
        "primary_need_description": client.primary_need_description,
        "project_identifier": client.project_identifier,
        "country_id": client.country_id,
        "city_id": client.city_id,
        "default_base_folder_path": client.default_base_folder_path,
        "status_id": client.status_id,
        "selected_languages": client.selected_languages,
        "price": client.price,
        "notes": client.notes,
        "category": client.category,
        "lead_source": client.lead_source,
        "created_by_user_id": client.created_by_user_id,
        "default_template_id": client.default_template_id,
        "created_at": client.created_at,
        "updated_at": client.updated_at,
        "is_deleted": bool(client.is_deleted),
        "deleted_at": client.deleted_at,
    }


def require_client(db: Session, client_id: str, *, include_deleted: bool = False) -> Client:
    """Returns the client or raises ``ClientNotFound``."""
    client = _CRUD.get_client_by_id(db, client_id, include_deleted=include_deleted)
    if client is None:
        raise ClientNotFound(
            f"Client '{client_id}' not found.",
            context={"client_id": client_id},
        )
    return client


def get_client(db: Session, client_id: str, *, include_deleted: bool = False) -> Dict[str, Any]:
    return _to_dict(require_client(db, client_id, include_deleted=include_deleted))


def _validate_project_identifier(
    db: Session, project_identifier: Optional[str], *, exclude_client_id: Optional[str] = None
) -> None:
    """
    ``project_identifier`` is the short code used to build project references,
    so two clients sharing one would produce ambiguous references. The database
    has no unique constraint on it, so the rule is enforced here.
    """
    if not project_identifier:
        return
    existing = _CRUD.get_client_by_project_identifier(db, project_identifier)
    if existing is not None and existing.client_id != exclude_client_id:
        raise ClientConflict(
            f"Project identifier '{project_identifier}' is already used by another client.",
            code="duplicate_project_identifier",
            context={"project_identifier": project_identifier,
                     "client_id": existing.client_id},
        )


def create_client(db: Session, payload: ClientCreate, *, created_by_user_id: str) -> Dict[str, Any]:
    """
    Registers a client.

    ``created_by_user_id`` comes from the authenticated user, never from the
    request body. The CRUD also creates the client's default order and project,
    which is what makes a freshly registered client immediately usable in the
    production flow.
    """
    if not created_by_user_id:
        raise ClientValidationFailed(
            "created_by_user_id is required to register a client.",
            code="missing_creator",
        )

    _validate_project_identifier(db, payload.project_identifier)

    data = payload.model_dump(exclude_none=True)
    data["created_by_user_id"] = created_by_user_id

    result = _CRUD.add_client(db, data)
    if not result.get("success"):
        raise ClientValidationFailed(
            result.get("error") or "Failed to create the client.",
            code="client_creation_failed",
        )

    return get_client(db, result["client_id"])


def update_client(db: Session, client_id: str, payload: ClientUpdate) -> Dict[str, Any]:
    """Partial update. Only the provided, writable fields are written."""
    require_client(db, client_id)

    data = {
        key: value
        for key, value in payload.model_dump(exclude_unset=True).items()
        if key in _WRITABLE_FIELDS
    }
    if not data:
        # Nothing to do: return the current state rather than a 400, so a
        # client that re-sends an unchanged form is not punished.
        return get_client(db, client_id)

    if "project_identifier" in data:
        _validate_project_identifier(db, data["project_identifier"], exclude_client_id=client_id)

    result = _CRUD.update_client(db, client_id, data)
    if not result.get("success"):
        raise ClientValidationFailed(
            result.get("error") or "Failed to update the client.",
            code="client_update_failed",
        )

    return get_client(db, client_id)


def delete_client(db: Session, client_id: str) -> Dict[str, Any]:
    """
    Soft-deletes a client (``is_deleted`` + archived status).

    A soft delete is used rather than a hard one because production orders,
    invoices and documents reference the client: removing the row would orphan
    them.
    """
    require_client(db, client_id)

    result = _CRUD.delete_client(db, client_id)
    if not result.get("success"):
        raise ClientValidationFailed(
            result.get("error") or "Failed to delete the client.",
            code="client_deletion_failed",
        )
    return {"client_id": client_id, "deleted": True, "message": result.get("message")}


def list_clients(
    db: Session,
    *,
    skip: int = 0,
    limit: int = 100,
    search: Optional[str] = None,
    category: Optional[str] = None,
    status_id: Optional[int] = None,
    include_deleted: bool = False,
) -> Tuple[List[Dict[str, Any]], int]:
    """
    Lists clients with the filters and the pagination applied **in SQL**.

    Returns ``(rows, total)`` where ``total`` counts every matching row before
    pagination, so the caller can build a real page object. The previous
    approach (load everything, filter in Python) does not scale and cannot
    report a total.
    """
    query = db.query(Client)

    if not include_deleted:
        query = query.filter(Client.is_deleted == False)  # noqa: E712 - SQLAlchemy needs ==
    if category:
        query = query.filter(Client.category == category)
    if status_id is not None:
        query = query.filter(Client.status_id == status_id)
    if search:
        # ilike() renders as lower(x) LIKE lower(y) on SQLite, so the match is
        # case-insensitive on every supported backend.
        pattern = f"%{search}%"
        query = query.filter(
            Client.client_name.ilike(pattern) | Client.company_name.ilike(pattern)
        )

    total = query.count()
    rows = query.order_by(Client.client_name).offset(skip).limit(limit).all()
    return [_to_dict(row) for row in rows], total


def search_clients(db: Session, query_text: str, *, limit: int = 10) -> List[Dict[str, Any]]:
    """Lightweight name search, used by the production order form."""
    return _CRUD.search_clients_by_name(db, query_text, limit=limit)


__all__ = [
    "require_client",
    "get_client",
    "create_client",
    "update_client",
    "delete_client",
    "list_clients",
    "search_clients",
]
