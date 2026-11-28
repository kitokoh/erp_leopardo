"""
Pydantic schemas for the partner module.

Naming convention (same as the client and production modules)
-------------------------------------------------------------
* ``PartnerCreate``  -> payload to register a partner
* ``PartnerUpdate``  -> partial update
* ``PartnerRead``    -> what the API returns
* ``PartnerPage``    -> one page plus the total

Field names are the *database* names (``partner_name``, ``partner_category_id``,
``partner_type``, ...) so a payload can be handed to the CRUD layer without a
translation table, and the desktop dialogs keep consuming the same shape.

Why ``partner_type`` and ``collaboration_end_date`` are here
------------------------------------------------------------
Both are written by ``partners_crud.add_partner`` / ``update_partner`` and read
back by the partner dialog, but the migration that created the columns
(``d9b3e5f7a1c2``) is recent. Exposing them in the API is what makes the
"grossiste vs producteur" distinction of the B2B flow expressible from the
platform rather than only from the desktop app.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field, field_validator


class PartnerCreate(BaseModel):
    """Payload to register a partner (supplier, subcontractor, distributor)."""

    partner_name: str = Field(..., min_length=1, max_length=255,
                              description="Name of the partner company")
    partner_category_id: Optional[int] = None
    contact_person_name: Optional[str] = Field(default=None, max_length=255)
    email: Optional[str] = Field(default=None, max_length=255)
    phone: Optional[str] = Field(default=None, max_length=64)
    address: Optional[str] = None
    website_url: Optional[str] = Field(default=None, max_length=512)
    services_offered: Optional[str] = None
    notes: Optional[str] = None
    status: Optional[str] = Field(default="Active", max_length=64)
    collaboration_start_date: Optional[str] = Field(
        default=None, max_length=32,
        description="ISO date (YYYY-MM-DD) the collaboration started",
    )
    collaboration_end_date: Optional[str] = Field(
        default=None, max_length=32,
        description="ISO date (YYYY-MM-DD) the collaboration ended, if it did",
    )
    partner_type: Optional[str] = Field(
        default=None, max_length=64,
        description="Free-form partner kind, e.g. 'supplier', 'subcontractor'",
    )

    @field_validator("partner_name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("partner_name must not be blank")
        return cleaned


class PartnerUpdate(BaseModel):
    """Partial update of a partner. Only the provided fields are written."""

    partner_name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    partner_category_id: Optional[int] = None
    contact_person_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    address: Optional[str] = None
    website_url: Optional[str] = None
    services_offered: Optional[str] = None
    notes: Optional[str] = None
    status: Optional[str] = None
    collaboration_start_date: Optional[str] = None
    collaboration_end_date: Optional[str] = None
    partner_type: Optional[str] = None

    @field_validator("partner_name")
    @classmethod
    def _strip_name(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("partner_name must not be blank")
        return cleaned


class PartnerRead(BaseModel):
    """A partner as returned by the API."""

    partner_id: str
    partner_name: str
    partner_category_id: Optional[int] = None
    partner_category_name: Optional[str] = None
    contact_person_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    address: Optional[str] = None
    website_url: Optional[str] = None
    services_offered: Optional[str] = None
    notes: Optional[str] = None
    status: Optional[str] = None
    collaboration_start_date: Optional[str] = None
    collaboration_end_date: Optional[str] = None
    partner_type: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class PartnerPage(BaseModel):
    """One page of partners, with the total of matching rows."""

    partners: list[PartnerRead]
    total: int
    count: int
    skip: int
    limit: int
    has_more: bool


class PartnerCategoryCreate(BaseModel):
    """Payload to create a partner category."""

    category_name: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = None

    @field_validator("category_name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("category_name must not be blank")
        return cleaned


class PartnerCategoryRead(BaseModel):
    """A partner category as returned by the API."""

    partner_category_id: int
    category_name: str
    description: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


__all__ = [
    "PartnerCreate",
    "PartnerUpdate",
    "PartnerRead",
    "PartnerPage",
    "PartnerCategoryCreate",
    "PartnerCategoryRead",
]
