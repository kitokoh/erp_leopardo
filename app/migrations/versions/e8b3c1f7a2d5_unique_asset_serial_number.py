"""Make company_assets.serial_number unique

Revision ID: e8b3c1f7a2d5
Revises: d7a2b9e4f6c3
Create Date: 2026-12-01

Why
---
``POST /assets/`` documents ``serial_number`` as "Unique serial number" and the
route has a dedicated branch that turns a duplicate into a 409::

    if "companyassets.serial_number" in str(e).lower() and "unique constraint failed" ...

That branch could never fire: the column had no unique index, so two assets
could share a serial number and the API happily returned 201 for both. The
duplicate check the client screen relies on did not exist in the database.

The index is created only if no duplicates are present; if there are, the
migration fails loudly rather than silently dropping rows.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e8b3c1f7a2d5"
down_revision: Union[str, Sequence[str], None] = "d7a2b9e4f6c3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_INDEX = "ix_company_assets_serial_number"


def _indexes(table: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return {index["name"] for index in inspector.get_indexes(table)}


def upgrade() -> None:
    if _INDEX in _indexes("company_assets"):
        return

    bind = op.get_bind()
    duplicates = bind.execute(
        sa.text(
            "SELECT serial_number, COUNT(*) AS n FROM company_assets "
            "WHERE serial_number IS NOT NULL GROUP BY serial_number HAVING n > 1"
        )
    ).fetchall()
    if duplicates:
        raise RuntimeError(
            "company_assets.serial_number has duplicates; resolve them before "
            f"applying this migration: {[row[0] for row in duplicates]}"
        )

    op.create_index(_INDEX, "company_assets", ["serial_number"], unique=True)


def downgrade() -> None:
    if _INDEX in _indexes("company_assets"):
        op.drop_index(_INDEX, table_name="company_assets")
