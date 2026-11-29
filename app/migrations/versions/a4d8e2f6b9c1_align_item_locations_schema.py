"""Align item_locations / item_storage_locations with the code that uses them

Revision ID: a4d8e2f6b9c1
Revises: e7c4a9d2b6f8
Create Date: 2026-11-29

Why
---
``item_locations_crud`` and the inventory GUI (``inventory_browser_widget``)
both read and write columns that neither the initial migration nor
``init_schema`` ever created:

* ``item_locations.description`` and ``item_locations.visual_coordinates`` —
  written by ``add_item_location`` and ``update_item_location``, and edited in
  the GUI's location dialog.
* ``item_storage_locations.quantity``, ``notes``, ``created_at`` and
  ``updated_at`` — written by ``link_item_to_location`` and read by
  ``get_locations_for_item`` / ``get_items_in_location``.

The result was that **creating a storage location and linking an item to it
failed on every installation**: SQLite answered ``no such column`` and the CRUD
turned that into ``{'success': False}``, which the GUI shows as a generic
failure. The tables only had ``quantity_at_location`` / ``last_updated``, the
names used by ``init_schema``.

The code and the GUI agree with each other; only the schema was behind, so the
schema is what this migration aligns. ``quantity_at_location`` and
``last_updated`` are kept (they are still read by ``init_schema``-created
databases and by nothing else), and the new columns are nullable so existing
rows stay valid.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a4d8e2f6b9c1"
down_revision: Union[str, Sequence[str], None] = "e7c4a9d2b6f8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _columns(table: str) -> set[str]:
    """Existing column names of ``table`` (SQLite has no ``ADD COLUMN IF NOT EXISTS``)."""
    inspector = sa.inspect(op.get_bind())
    return {column["name"] for column in inspector.get_columns(table)}


def upgrade() -> None:
    existing = _columns("item_locations")
    with op.batch_alter_table("item_locations") as batch:
        if "description" not in existing:
            batch.add_column(sa.Column("description", sa.Text(), nullable=True))
        if "visual_coordinates" not in existing:
            batch.add_column(sa.Column("visual_coordinates", sa.Text(), nullable=True))

    existing = _columns("item_storage_locations")
    with op.batch_alter_table("item_storage_locations") as batch:
        if "quantity" not in existing:
            batch.add_column(sa.Column("quantity", sa.REAL(), nullable=True))
        if "notes" not in existing:
            batch.add_column(sa.Column("notes", sa.Text(), nullable=True))
        if "created_at" not in existing:
            batch.add_column(sa.Column("created_at", sa.DateTime(), nullable=True))
        if "updated_at" not in existing:
            batch.add_column(sa.Column("updated_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    existing = _columns("item_storage_locations")
    with op.batch_alter_table("item_storage_locations") as batch:
        for column in ("updated_at", "created_at", "notes", "quantity"):
            if column in existing:
                batch.drop_column(column)

    existing = _columns("item_locations")
    with op.batch_alter_table("item_locations") as batch:
        for column in ("visual_coordinates", "description"):
            if column in existing:
                batch.drop_column(column)
