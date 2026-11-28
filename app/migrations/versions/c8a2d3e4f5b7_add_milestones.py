"""add milestones table

Revision ID: c8a2d3e4f5b7
Revises: b7f1c2d4e5a6
Create Date: 2026-11-24 09:00:00.000000

`app/db/cruds/projects/milestones_crud.py` has always read and written a
`milestones` table, and the production screens call it, but no migration ever
created it. Every call therefore raised
`sqlite3.OperationalError: no such table: milestones`, which the CRUD swallowed
and turned into an empty list / a falsy return: milestones silently never
worked, and the production order detail screen showed an empty milestone list
with no error.

This migration creates the table with the columns the CRUD already uses
(project_id, milestone_name, description, due_date, status_id, created_at,
updated_at) plus a cascade from `projects` so deleting an order removes its
milestones.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c8a2d3e4f5b7'
down_revision: Union[str, Sequence[str], None] = 'b7f1c2d4e5a6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create the milestones table."""
    op.create_table(
        'milestones',
        sa.Column('milestone_id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('project_id', sa.String(), nullable=False),
        sa.Column('milestone_name', sa.String(), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('due_date', sa.Date(), nullable=False),
        sa.Column('status_id', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['project_id'], ['projects.project_id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['status_id'], ['status_settings.status_id'], ),
        sa.PrimaryKeyConstraint('milestone_id'),
    )
    op.create_index('ix_milestones_project_id', 'milestones', ['project_id'])
    op.create_index('ix_milestones_due_date', 'milestones', ['due_date'])


def downgrade() -> None:
    """Drop the milestones table."""
    op.drop_index('ix_milestones_due_date', table_name='milestones')
    op.drop_index('ix_milestones_project_id', table_name='milestones')
    op.drop_table('milestones')
