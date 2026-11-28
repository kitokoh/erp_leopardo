"""align partners schema with partners_crud

Revision ID: d9b3e5f7a1c2
Revises: c8a2d3e4f5b7
Create Date: 2026-11-24 10:30:00.000000

`app/db/cruds/misc/partners_crud.py` — the module behind the partner screens and
the partner API — reads and writes columns and a table that no migration ever
created. Every one of those calls therefore raised
`sqlite3.OperationalError: no such column` / `no such table`, which the CRUD
caught and turned into ``None`` / ``False`` / ``[]``: the partner module looked
like it worked while silently persisting nothing.

Concretely, this migration adds:

* ``partners.collaboration_end_date`` and ``partners.partner_type`` — written by
  ``add_partner`` / ``update_partner`` and read back by the partner dialog.
* ``partner_documents.partner_id``, ``document_name``, ``document_type``,
  ``description``, ``updated_at`` — ``add_partner_document`` inserts all of
  them, while the table only had ``document_id``, ``file_path_relative`` and
  ``created_at``.
* the ``partner_interactions`` table — ``add_partner_interaction`` and its
  siblings have always targeted it; it did not exist.

The columns are added with ``batch_alter_table`` so the migration also works on
SQLite, which cannot ``ALTER TABLE ... ADD COLUMN`` with a foreign key or drop
columns in place. Existing rows keep their data; the new columns are nullable.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd9b3e5f7a1c2'
down_revision: Union[str, Sequence[str], None] = 'c8a2d3e4f5b7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add the columns and the table the partner CRUD already uses."""
    with op.batch_alter_table('partners', schema=None) as batch_op:
        batch_op.add_column(sa.Column('collaboration_end_date', sa.String(), nullable=True))
        batch_op.add_column(sa.Column('partner_type', sa.String(), nullable=True))

    with op.batch_alter_table('partner_documents', schema=None) as batch_op:
        batch_op.add_column(sa.Column('partner_id', sa.String(), nullable=True))
        batch_op.add_column(sa.Column('document_name', sa.String(), nullable=True))
        batch_op.add_column(sa.Column('document_type', sa.String(), nullable=True))
        batch_op.add_column(sa.Column('description', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('updated_at', sa.DateTime(), nullable=True))
        batch_op.create_foreign_key(
            'fk_partner_documents_partner_id', 'partners',
            ['partner_id'], ['partner_id'], ondelete='CASCADE',
        )
        batch_op.create_index('ix_partner_documents_partner_id', ['partner_id'])

    op.create_table(
        'partner_interactions',
        sa.Column('interaction_id', sa.String(), nullable=False),
        sa.Column('partner_id', sa.String(), nullable=False),
        sa.Column('interaction_date', sa.String(), nullable=False),
        sa.Column('interaction_type', sa.String(), nullable=False),
        sa.Column('notes', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['partner_id'], ['partners.partner_id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('interaction_id'),
    )
    op.create_index('ix_partner_interactions_partner_id', 'partner_interactions', ['partner_id'])
    op.create_index('ix_partner_interactions_date', 'partner_interactions', ['interaction_date'])


def downgrade() -> None:
    """Remove what :func:`upgrade` added."""
    op.drop_index('ix_partner_interactions_date', table_name='partner_interactions')
    op.drop_index('ix_partner_interactions_partner_id', table_name='partner_interactions')
    op.drop_table('partner_interactions')

    with op.batch_alter_table('partner_documents', schema=None) as batch_op:
        batch_op.drop_index('ix_partner_documents_partner_id')
        batch_op.drop_constraint('fk_partner_documents_partner_id', type_='foreignkey')
        batch_op.drop_column('updated_at')
        batch_op.drop_column('description')
        batch_op.drop_column('document_type')
        batch_op.drop_column('document_name')
        batch_op.drop_column('partner_id')

    with op.batch_alter_table('partners', schema=None) as batch_op:
        batch_op.drop_column('partner_type')
        batch_op.drop_column('collaboration_end_date')
