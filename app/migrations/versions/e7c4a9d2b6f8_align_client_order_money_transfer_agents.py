"""align client_order_money_transfer_agents with its CRUD

Revision ID: e7c4a9d2b6f8
Revises: c5e9a2b7d4f1
Create Date: 2026-11-27

Why this migration exists
-------------------------
``client_order_money_transfer_agents_crud`` writes and reads six columns that
the table never had: ``assignment_id`` (it used it as the primary key),
``agent_id``, ``assignment_details``, ``fee_estimate``, ``assigned_at``,
``email_status`` and ``deleted_at``. The real primary key is
``client_order_money_transfer_agent_id`` and the agent column is
``money_transfer_agent_id``.

Consequence: every ``INSERT`` raised ``sqlite3.OperationalError: no such
column``, which the CRUD swallowed into ``{'success': False}``. Assigning a
money-transfer agent to a client order — the whole point of the GUI dialog
``assign_money_transfer_agent_dialog`` — never worked, and the listing queries
returned ``[]`` because their ``SELECT`` named the same missing columns.

The columns are added rather than renamed so that existing rows (which only
carry the real key and the two foreign keys) stay valid: the new columns are
nullable, and the CRUD keeps writing the real primary key.
"""

from alembic import op
import sqlalchemy as sa

revision = "e7c4a9d2b6f8"
down_revision = "c5e9a2b7d4f1"
branch_labels = None
depends_on = None

_NEW_COLUMNS = (
    ("assignment_details", sa.Text()),
    ("fee_estimate", sa.Float()),
    ("assigned_at", sa.DateTime()),
    ("email_status", sa.String(length=32)),
    ("deleted_at", sa.DateTime()),
)


def upgrade() -> None:
    with op.batch_alter_table("client_order_money_transfer_agents") as batch:
        for name, column_type in _NEW_COLUMNS:
            batch.add_column(sa.Column(name, column_type, nullable=True))
    op.create_index(
        "ix_coma_client_order",
        "client_order_money_transfer_agents",
        ["client_id", "order_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_coma_client_order", table_name="client_order_money_transfer_agents")
    with op.batch_alter_table("client_order_money_transfer_agents") as batch:
        for name, _ in reversed(_NEW_COLUMNS):
            batch.drop_column(name)
