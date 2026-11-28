"""add uniqueness constraints to asset_media_links

Revision ID: a3c7e9b1d5f2
Revises: f2a5b7c9d3e4
Create Date: 2026-11-26

Why this migration exists
-------------------------
``asset_media_links`` links a media item to an asset at a given display
position. The CRUD (``app/db/cruds/misc/asset_media_links_crud.py``) is written
against two invariants:

* the same media item cannot be linked twice to the same asset
  (``UNIQUE (asset_id, media_item_id)``);
* two links of one asset cannot share a display position
  (``UNIQUE (asset_id, display_order)``).

Neither constraint exists in the schema created by the initial migration, so the
CRUD's duplicate handling was dead code: a double-click in the asset gallery
silently created a second row for the same photo, and two photos could claim
position 0 — the gallery order then depended on the row order SQLite happened to
return.

The constraints are added on the real table. ``display_order`` is nullable, and
SQLite treats NULLs as distinct in a UNIQUE index, so links created without an
explicit order are unaffected.
"""

from alembic import op


revision = "a3c7e9b1d5f2"
down_revision = "f2a5b7c9d3e4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("asset_media_links") as batch_op:
        batch_op.create_unique_constraint(
            "uq_asset_media_links_asset_media", ["asset_id", "media_item_id"]
        )
        batch_op.create_unique_constraint(
            "uq_asset_media_links_asset_order", ["asset_id", "display_order"]
        )


def downgrade() -> None:
    with op.batch_alter_table("asset_media_links") as batch_op:
        batch_op.drop_constraint("uq_asset_media_links_asset_order", type_="unique")
        batch_op.drop_constraint("uq_asset_media_links_asset_media", type_="unique")
