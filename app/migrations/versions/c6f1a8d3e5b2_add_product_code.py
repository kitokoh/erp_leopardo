"""Add products.product_code, used by the API, the GUI and proformas

Revision ID: c6f1a8d3e5b2
Revises: b5e9f3a7c2d4
Create Date: 2026-11-29

Why
---
``product_code`` is a first-class concept everywhere except in the database:

* ``app/api/models.py`` declares it **required** on ``ProductBase``, so
  ``POST /api/products`` cannot even be called without it;
* ``app/api/products.py`` exposes ``GET /api/products/code/{product_code}``;
* ``commande_dialog``, the restaurant module and ``proformas`` all read it.

The ``products`` table never had the column. ``products_crud.add_product`` had
been patched to stop writing it (which fixed the ``no such column`` crash but
left the field silently dropped), and the API kept calling
``get_product_by_code`` — a function that does not exist. The result: creating a
product through the API returned 500, and the product code the GUI shows was
always empty.

The column is added nullable with a unique index: existing rows have no code,
and SQLite allows several NULLs in a unique index, so the migration is safe on a
populated database. New rows get a code from the API/GUI.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c6f1a8d3e5b2"
down_revision: Union[str, Sequence[str], None] = "b5e9f3a7c2d4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _columns(table: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return {column["name"] for column in inspector.get_columns(table)}


def upgrade() -> None:
    if "product_code" not in _columns("products"):
        with op.batch_alter_table("products") as batch:
            batch.add_column(sa.Column("product_code", sa.String(length=64), nullable=True))
        op.create_index(
            "ix_products_product_code", "products", ["product_code"], unique=True
        )


def downgrade() -> None:
    if "product_code" in _columns("products"):
        op.drop_index("ix_products_product_code", table_name="products")
        with op.batch_alter_table("products") as batch:
            batch.drop_column("product_code")
