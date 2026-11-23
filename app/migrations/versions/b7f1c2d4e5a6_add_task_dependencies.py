"""add task_dependencies table

Revision ID: b7f1c2d4e5a6
Revises: a6de7289bbd6
Create Date: 2026-11-23 20:00:00.000000

Adds the `task_dependencies` table used to model the execution order of
production steps (rows of `tasks`). Before this migration the table did not
exist, so `tasks_crud.add_task_dependency()` / `get_predecessor_tasks()` /
`remove_task_dependency()` were stubs that returned a hard-coded success
without persisting anything.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b7f1c2d4e5a6'
down_revision: Union[str, Sequence[str], None] = 'a6de7289bbd6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create the task_dependencies table."""
    op.create_table(
        'task_dependencies',
        sa.Column('dependency_id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('task_id', sa.Integer(), nullable=False),
        sa.Column('depends_on_task_id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
        sa.ForeignKeyConstraint(['task_id'], ['tasks.task_id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['depends_on_task_id'], ['tasks.task_id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('dependency_id'),
        sa.UniqueConstraint('task_id', 'depends_on_task_id', name='uq_task_dependency'),
    )
    op.create_index('ix_task_dependencies_task_id', 'task_dependencies', ['task_id'])
    op.create_index('ix_task_dependencies_depends_on', 'task_dependencies', ['depends_on_task_id'])


def downgrade() -> None:
    """Drop the task_dependencies table."""
    op.drop_index('ix_task_dependencies_depends_on', table_name='task_dependencies')
    op.drop_index('ix_task_dependencies_task_id', table_name='task_dependencies')
    op.drop_table('task_dependencies')
