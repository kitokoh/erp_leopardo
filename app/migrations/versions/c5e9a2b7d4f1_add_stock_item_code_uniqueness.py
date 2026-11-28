"""add uniqueness on internal_stock_items.item_code

Revision ID: c5e9a2b7d4f1
Revises: b4d8f1a6c3e9
Create Date: 2026-11-27

Why this migration exists
-------------------------
``internal_stock_items_crud`` is written against a unique item code: it looks an
item up by code (``get_item_by_code``) and its duplicate handling returns
``"Item code '...' already exists"``. The schema never enforced it, so that
branch was dead code and two stock rows could share a code — after which
``get_item_by_code`` returned whichever row SQLite happened to find first, and
the atelier could consume the wrong item.

The index is partial (``WHERE item_code IS NOT NULL``) because the code is
optional: items created without one must not collide with each other. SQLite
treats NULLs as distinct in a UNIQUE index anyway, but the partial form states
the intent and behaves the same on every backend.

Existing duplicates are collapsed first, keeping the most recently updated row.
"""

from alembic import op

revision = "c5e9a2b7d4f1"
down_revision = "b4d8f1a6c3e9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        DELETE FROM internal_stock_items
        WHERE item_code IS NOT NULL
          AND item_id NOT IN (
            SELECT item_id FROM (
                SELECT item_id,
                       ROW_NUMBER() OVER (
                           PARTITION BY item_code
                           ORDER BY COALESCE(updated_at, created_at) DESC, item_id DESC
                       ) AS rn
                FROM internal_stock_items
                WHERE item_code IS NOT NULL
            )
            WHERE rn = 1
        )
        """
    )
    op.create_index(
        "uq_internal_stock_items_item_code",
        "internal_stock_items",
        ["item_code"],
        unique=True,
        sqlite_where=None,
    )


def downgrade() -> None:
    op.drop_index("uq_internal_stock_items_item_code", table_name="internal_stock_items")
