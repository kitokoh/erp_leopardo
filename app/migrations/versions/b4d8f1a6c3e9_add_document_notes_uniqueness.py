"""add uniqueness constraints to the document-notes tables

Revision ID: b4d8f1a6c3e9
Revises: a3c7e9b1d5f2
Create Date: 2026-11-27

Why this migration exists
-------------------------
Both notes CRUDs are written against an invariant the schema never enforced:

* ``default_document_notes`` — one note per ``(document_type, language_code)``.
  ``add_default_document_note`` returns ``None`` when the pair already exists,
  and ``get_default_document_note`` fetches by that pair. Without the constraint
  the "already exists" branch was dead code: a second note for the same pair was
  inserted, and which one a generated document carried then depended on the row
  order SQLite happened to return.
* ``commande_document_notes`` — one note per ``commande_document_id``.
  ``upsert_commande_document_note`` relies on it to replace rather than append.

Both constraints are added on the real tables. Existing duplicate rows would
make the index creation fail, so duplicates are collapsed first, keeping the
most recently updated row of each group (the one a user last edited).
"""

from alembic import op

revision = "b4d8f1a6c3e9"
down_revision = "a3c7e9b1d5f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Collapse pre-existing duplicates, keeping the most recently updated row.
    op.execute(
        """
        DELETE FROM default_document_notes
        WHERE id NOT IN (
            SELECT id FROM (
                SELECT id,
                       ROW_NUMBER() OVER (
                           PARTITION BY document_type, language_code
                           ORDER BY COALESCE(updated_at, created_at) DESC, id DESC
                       ) AS rn
                FROM default_document_notes
            )
            WHERE rn = 1
        )
        """
    )
    op.execute(
        """
        DELETE FROM commande_document_notes
        WHERE id NOT IN (
            SELECT id FROM (
                SELECT id,
                       ROW_NUMBER() OVER (
                           PARTITION BY commande_document_id
                           ORDER BY COALESCE(updated_at, created_at) DESC, id DESC
                       ) AS rn
                FROM commande_document_notes
            )
            WHERE rn = 1
        )
        """
    )

    op.create_index(
        "uq_default_document_notes_type_language",
        "default_document_notes",
        ["document_type", "language_code"],
        unique=True,
    )
    op.create_index(
        "uq_commande_document_notes_document",
        "commande_document_notes",
        ["commande_document_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_commande_document_notes_document", table_name="commande_document_notes")
    op.drop_index("uq_default_document_notes_type_language", table_name="default_document_notes")
