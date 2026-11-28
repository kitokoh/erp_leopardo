"""add uploader_user_id to media_items

Revision ID: f2a5b7c9d3e4
Revises: e1f4a6b8c2d3
Create Date: 2026-11-24

Why this migration exists
-------------------------
``app/media_manager/operations.py`` filters media by uploader
(``filter_by_uploader_id``) and every insert passes an ``uploader_user_id``, but
the ``media_items`` table created by the initial migration has **no such
column**. The module was never exercised against a migrated database (its tests
built their own schema), so the gap went unnoticed.

The column is nullable: existing rows predate the notion of an uploader, and a
media item without an owner must stay readable rather than break the listing.
"""

from alembic import op
import sqlalchemy as sa


revision = "f2a5b7c9d3e4"
down_revision = "e1f4a6b8c2d3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("media_items") as batch_op:
        batch_op.add_column(sa.Column("uploader_user_id", sa.String(), nullable=True))
        batch_op.create_index("ix_media_items_uploader_user_id", ["uploader_user_id"])


def downgrade() -> None:
    with op.batch_alter_table("media_items") as batch_op:
        batch_op.drop_index("ix_media_items_uploader_user_id")
        batch_op.drop_column("uploader_user_id")
