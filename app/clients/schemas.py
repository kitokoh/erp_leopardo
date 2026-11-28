"""
Pydantic schemas for the client module.

Naming convention (same as the production module)
-------------------------------------------------
* ``ClientCreate``  -> payload to register a client
* ``ClientUpdate``  -> partial update
* ``ClientRead``    -> what the API returns

Field names are the *database* names (``client_name``, ``project_identifier``,
``status_id``, ...) so a payload can be handed to the CRUD layer without a
translation table, and the desktop GUI keeps consuming the same shape.

Why ``created_by_user_id`` is not in ``ClientCreate``
-----------------------------------------------------
The CRUD requires it, but it must never come from the request body: a caller
could then attribute a client to another user. The router fills it from the
authenticated user.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field, field_validator


class ClientCreate(BaseModel):
    """Payload to register a new client (a B2B customer)."""

    client_name: str = Field(..., min_length=1, max_length=255,
                             description="Name of the client / contact")
    company_name: Optional[str] = Field(default=None, max_length=255)
    primary_need_description: Optional[str] = None
    project_identifier: Optional[str] = Field(
        default=None, max_length=32,
        description="Short code used to build project references (e.g. 'ACMA')",
    )
    country_id: Optional[int] = None
    city_id: Optional[int] = None
    status_id: Optional[int] = None
    selected_languages: Optional[str] = None
    price: Optional[float] = Field(default=None, ge=0)
    notes: Optional[str] = None
    category: Optional[str] = Field(
        default=None,
        description="'grossiste' (distributor) or 'producteur' (produces itself)",
    )
    lead_source: Optional[str] = None
    default_template_id: Optional[int] = None

    @field_validator("client_name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("client_name must not be blank")
        return cleaned


class ClientUpdate(BaseModel):
    """Partial update of a client. Only the provided fields are written."""

    client_name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    company_name: Optional[str] = None
    primary_need_description: Optional[str] = None
    project_identifier: Optional[str] = Field(default=None, max_length=32)
    country_id: Optional[int] = None
    city_id: Optional[int] = None
    status_id: Optional[int] = None
    selected_languages: Optional[str] = None
    price: Optional[float] = Field(default=None, ge=0)
    notes: Optional[str] = None
    category: Optional[str] = None
    lead_source: Optional[str] = None
    default_template_id: Optional[int] = None

    @field_validator("client_name")
    @classmethod
    def _strip_name(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("client_name must not be blank")
        return cleaned


class ClientRead(BaseModel):
    """A client as returned by the API."""

    client_id: str
    client_name: str
    company_name: Optional[str] = None
    primary_need_description: Optional[str] = None
    project_identifier: Optional[str] = None
    country_id: Optional[int] = None
    city_id: Optional[int] = None
    default_base_folder_path: Optional[str] = None
    status_id: Optional[int] = None
    selected_languages: Optional[str] = None
    price: Optional[float] = None
    notes: Optional[str] = None
    category: Optional[str] = None
    lead_source: Optional[str] = None
    created_by_user_id: Optional[str] = None
    default_template_id: Optional[int] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    is_deleted: bool = False
    deleted_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class ClientPage(BaseModel):
    """One page of clients, with the total of matching rows."""

    clients: list[ClientRead]
    total: int
    count: int
    skip: int
    limit: int
    has_more: bool


__all__ = [
    "ClientCreate",
    "ClientUpdate",
    "ClientRead",
    "ClientPage",
]
