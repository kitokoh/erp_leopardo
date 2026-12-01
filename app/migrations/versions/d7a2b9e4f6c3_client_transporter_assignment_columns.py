"""Add the client/transporter assignment columns the CRUD already writes

Revision ID: d7a2b9e4f6c3
Revises: c6f1a8d3e5b2
Create Date: 2026-12-01

Why
---
``app/db/cruds/clients/client_transporters_crud.py`` inserts and reads four
columns that the ``client__transporters`` table never had::

    INSERT INTO client__transporters
        (client_id, transporter_id, transport_details, cost_estimate,
         assigned_at, email_status)

    SELECT ct.*, ..., ct.email_status FROM client__transporters ct ...

The table only declared ``client_transporter_id``, ``client_id``,
``transporter_id`` and ``assigned_at``. Every call therefore failed with
``no such column: transport_details`` (or ``email_status``), the CRUD swallowed
the ``sqlite3.Error`` and returned ``None``/``False`` — so **assigning a
transporter to a client silently did nothing**, and the "email status" column
the client screen displays was always empty.

The model ``ClientTransporters`` is aligned in the same commit so the ORM and
the migrations agree.

``email_status`` is added with a server default of ``'Pending'``: the CRUD
already writes ``'Pending'`` explicitly on insert, and existing rows (if any)
get the same value rather than NULL.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d7a2b9e4f6c3"
down_revision: Union[str, Sequence[str], None] = "c6f1a8d3e5b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "client__transporters"


def _columns(table: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return {column["name"] for column in inspector.get_columns(table)}


def upgrade() -> None:
    existing = _columns(_TABLE)
    with op.batch_alter_table(_TABLE) as batch:
        if "transport_details" not in existing:
            batch.add_column(sa.Column("transport_details", sa.Text(), nullable=True))
        if "cost_estimate" not in existing:
            batch.add_column(sa.Column("cost_estimate", sa.Float(), nullable=True))
        if "email_status" not in existing:
            batch.add_column(
                sa.Column(
                    "email_status",
                    sa.String(length=32),
                    nullable=False,
                    server_default="Pending",
                )
            )


def downgrade() -> None:
    existing = _columns(_TABLE)
    with op.batch_alter_table(_TABLE) as batch:
        if "email_status" in existing:
            batch.drop_column("email_status")
        if "cost_estimate" in existing:
            batch.drop_column("cost_estimate")
        if "transport_details" in existing:
            batch.drop_column("transport_details")
