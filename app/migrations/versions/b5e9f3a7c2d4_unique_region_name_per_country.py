"""Add the unique constraint regions_crud already relies on

Revision ID: b5e9f3a7c2d4
Revises: a4d8e2f6b9c1
Create Date: 2026-11-29

Why
---
``regions_crud.add_region`` handles a duplicate by catching
``sqlite3.IntegrityError`` and returning the id of the existing row:

    except sqlite3.IntegrityError as e:
        existing_region = self.get_region_by_name_and_country_id(...)
        return existing_region['region_id']

That branch could never run: ``regions`` had no unique constraint on
``(region_name, country_id)``, so the INSERT always succeeded and a second
"Paris, France" was created next to the first. The GUI's region picker then
showed the same region twice, and referents split across the two rows.

The constraint is what makes the CRUD's own error handling reachable, so it is
added here rather than changing the CRUD to a SELECT-then-INSERT (which would
race between two concurrent imports).

Existing duplicates are merged first: rows are re-pointed to the lowest
``region_id`` of their group before the constraint is created, otherwise the
migration would fail on any database that already has duplicates.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b5e9f3a7c2d4"
down_revision: Union[str, Sequence[str], None] = "a4d8e2f6b9c1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()

    # 1. Merge pre-existing duplicates onto the lowest region_id of each group.
    duplicates = bind.execute(
        sa.text(
            """
            SELECT region_name, country_id, MIN(region_id) AS keep_id
            FROM regions
            GROUP BY region_name, country_id
            HAVING COUNT(*) > 1
            """
        )
    ).fetchall()

    for region_name, country_id, keep_id in duplicates:
        bind.execute(
            sa.text(
                """
                UPDATE referents
                SET region_id = :keep_id
                WHERE region_id IN (
                    SELECT region_id FROM regions
                    WHERE region_name = :name AND country_id = :country
                      AND region_id != :keep_id
                )
                """
            ),
            {"keep_id": keep_id, "name": region_name, "country": country_id},
        )
        bind.execute(
            sa.text(
                """
                DELETE FROM regions
                WHERE region_name = :name AND country_id = :country
                  AND region_id != :keep_id
                """
            ),
            {"name": region_name, "country": country_id, "keep_id": keep_id},
        )

    # 2. The constraint the CRUD's IntegrityError branch expects.
    with op.batch_alter_table("regions") as batch:
        batch.create_unique_constraint(
            "uq_regions_name_country", ["region_name", "country_id"]
        )


def downgrade() -> None:
    with op.batch_alter_table("regions") as batch:
        batch.drop_constraint("uq_regions_name_country", type_="unique")
