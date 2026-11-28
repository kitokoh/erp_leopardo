"""
Tests for ``app/db/cruds/misc/notes_crud.py``.

The previous version built its own schema with PascalCase table names
(``DefaultDocumentNotes``, ``CommandeDocumentNotes``) and columns the migrations
never create, then called ``initialize_database()`` with no argument. It could
not run against the real database at all.

These tests run against a real, migrated SQLite database (Alembic head) and the
real table names (``default_document_notes``, ``commande_document_notes``,
``client_documents``).

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/db/cruds/test_notes_crud.py -q
"""

import uuid

from app.db.cruds.misc import notes_crud
from app.tests.db.alembic_db import migrated_sqlite  # noqa: F401 - fixture


def _unique(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def _create_client_document(conn, document_id, order_identifier=None):
    """
    Inserts the ``client_documents`` row a note hangs off.

    ``commande_document_notes.commande_document_id`` is a real foreign key to
    ``client_documents.document_id``, so a note cannot exist for a document that
    does not. The old tests never noticed: their hand-built schema had no
    foreign keys at all.
    """
    conn.execute(
        """
        INSERT INTO client_documents (document_id, client_id, order_identifier, document_name, created_at)
        VALUES (?, ?, ?, ?, datetime('now'))
        """,
        (document_id, None, order_identifier, "Document.pdf"),
    )
    conn.commit()
    return document_id


# --------------------------------------------------------------------------- #
# Default document notes
# --------------------------------------------------------------------------- #
def test_add_and_get_default_document_note(migrated_sqlite):
    conn = migrated_sqlite
    doc_type = _unique("invoice")

    note_id = notes_crud.add_default_document_note(doc_type, "fr", "Paiement à 30 jours.", conn=conn)
    assert note_id is not None

    note = notes_crud.get_default_document_note(doc_type, "fr", conn=conn)
    assert note is not None
    assert note["note_content"] == "Paiement à 30 jours."
    assert note["document_type"] == doc_type
    assert note["language_code"] == "fr"


def test_add_default_document_note_unique_constraint(migrated_sqlite):
    conn = migrated_sqlite
    doc_type = _unique("quote")

    assert notes_crud.add_default_document_note(doc_type, "en", "First.", conn=conn) is not None
    # (document_type, language_code) is the natural key: the second insert must
    # be refused, not silently duplicated.
    assert notes_crud.add_default_document_note(doc_type, "en", "Second.", conn=conn) is None

    note = notes_crud.get_default_document_note(doc_type, "en", conn=conn)
    assert note["note_content"] == "First."


def test_update_default_document_note(migrated_sqlite):
    conn = migrated_sqlite
    doc_type = _unique("packing")

    note_id = notes_crud.add_default_document_note(doc_type, "fr", "Avant.", conn=conn)
    assert notes_crud.update_default_document_note(note_id, note_content="Après.", conn=conn) is True

    note = notes_crud.get_default_document_note(doc_type, "fr", conn=conn)
    assert note["note_content"] == "Après."


def test_delete_default_document_note(migrated_sqlite):
    conn = migrated_sqlite
    doc_type = _unique("delivery")

    note_id = notes_crud.add_default_document_note(doc_type, "fr", "À supprimer.", conn=conn)
    assert notes_crud.delete_default_document_note(note_id, conn=conn) is True
    assert notes_crud.get_default_document_note(doc_type, "fr", conn=conn) is None


def test_list_default_document_notes(migrated_sqlite):
    conn = migrated_sqlite
    first = _unique("list_a")
    second = _unique("list_b")
    notes_crud.add_default_document_note(first, "fr", "Note A.", conn=conn)
    notes_crud.add_default_document_note(second, "en", "Note B.", conn=conn)

    notes = notes_crud.list_default_document_notes(conn=conn)
    types = {note["document_type"] for note in notes}
    assert first in types
    assert second in types


# --------------------------------------------------------------------------- #
# Order-document notes
# --------------------------------------------------------------------------- #
def test_add_and_get_commande_document_note(migrated_sqlite):
    conn = migrated_sqlite
    document_id = _create_client_document(conn, _unique("doc"))

    note_id = notes_crud.add_commande_document_note(document_id, "Note de commande.", "fr", conn=conn)
    assert note_id is not None

    note = notes_crud.get_commande_document_note(document_id, conn=conn)
    assert note is not None
    assert note["note_content"] == "Note de commande."


def test_add_commande_document_note_unique_constraint(migrated_sqlite):
    conn = migrated_sqlite
    document_id = _create_client_document(conn, _unique("doc"))

    assert notes_crud.add_commande_document_note(document_id, "Première.", "fr", conn=conn) is not None
    # One note per order document.
    assert notes_crud.add_commande_document_note(document_id, "Deuxième.", "fr", conn=conn) is None


def test_update_commande_document_note(migrated_sqlite):
    conn = migrated_sqlite
    document_id = _create_client_document(conn, _unique("doc"))

    note_id = notes_crud.add_commande_document_note(document_id, "Avant.", "fr", conn=conn)
    assert notes_crud.update_commande_document_note(note_id=note_id, note_content="Après.", conn=conn) is True

    note = notes_crud.get_commande_document_note(document_id, conn=conn)
    assert note["note_content"] == "Après."


def test_upsert_commande_document_note(migrated_sqlite):
    conn = migrated_sqlite
    document_id = _create_client_document(conn, _unique("doc"))

    first_id = notes_crud.upsert_commande_document_note(document_id, "Version 1.", "fr", conn=conn)
    assert first_id is not None

    second_id = notes_crud.upsert_commande_document_note(document_id, "Version 2.", "fr", conn=conn)
    # An upsert replaces the row, it does not add a second one.
    assert second_id == first_id

    note = notes_crud.get_commande_document_note(document_id, conn=conn)
    assert note["note_content"] == "Version 2."


def test_delete_commande_document_note(migrated_sqlite):
    conn = migrated_sqlite
    document_id = _create_client_document(conn, _unique("doc"))

    notes_crud.add_commande_document_note(document_id, "À supprimer.", "fr", conn=conn)
    assert notes_crud.delete_commande_document_note(commande_document_id=document_id, conn=conn) is True
    assert notes_crud.get_commande_document_note(document_id, conn=conn) is None


def test_get_effective_document_note_prefers_the_order_note(migrated_sqlite):
    conn = migrated_sqlite
    doc_type = _unique("invoice")
    document_id = _create_client_document(conn, _unique("doc"))

    notes_crud.add_default_document_note(doc_type, "fr", "Note par défaut.", conn=conn)
    notes_crud.add_commande_document_note(document_id, "Note spécifique.", "fr", conn=conn)

    effective = notes_crud.get_effective_document_note(document_id, doc_type, "fr", conn=conn)
    assert effective == "Note spécifique."


def test_get_effective_document_note_falls_back_to_the_default(migrated_sqlite):
    conn = migrated_sqlite
    doc_type = _unique("invoice")

    notes_crud.add_default_document_note(doc_type, "fr", "Note par défaut.", conn=conn)

    effective = notes_crud.get_effective_document_note(
        _create_client_document(conn, _unique("doc")), doc_type, "fr", conn=conn
    )
    assert effective == "Note par défaut."


def test_get_effective_document_note_returns_none_when_nothing_is_set(migrated_sqlite):
    conn = migrated_sqlite
    assert notes_crud.get_effective_document_note(
        _create_client_document(conn, _unique("doc")), _unique("type"), "fr", conn=conn
    ) is None


def test_list_commande_document_notes_for_commande(migrated_sqlite):
    """
    The listing joins ``client_documents`` on ``order_identifier``.

    It used to join on ``cd.commande_id``, a column that does not exist, so the
    query raised and the error was swallowed into an empty list: the listing
    always looked empty.
    """
    conn = migrated_sqlite
    order_identifier = _unique("order")
    document_id = _unique("doc")

    _create_client_document(conn, document_id, order_identifier=order_identifier)
    notes_crud.add_commande_document_note(document_id, "Note liée à la commande.", "fr", conn=conn)

    notes = notes_crud.list_commande_document_notes_for_commande(order_identifier, conn=conn)
    assert len(notes) == 1
    assert notes[0]["note_content"] == "Note liée à la commande."


def test_list_commande_document_notes_for_unknown_commande(migrated_sqlite):
    conn = migrated_sqlite
    assert notes_crud.list_commande_document_notes_for_commande(_unique("nope"), conn=conn) == []


# --------------------------------------------------------------------------- #
# SQL pagination of the default-note listing
# --------------------------------------------------------------------------- #
def test_list_default_document_notes_paginates_in_sql(migrated_sqlite):
    conn = migrated_sqlite
    marker = _unique("page")
    for index in range(3):
        notes_crud.add_default_document_note(f"{marker}_{index}", "fr", f"Note {index}.", conn=conn)

    first_page = notes_crud.list_default_document_notes(
        filters={"search": marker}, limit=2, offset=0, conn=conn
    )
    assert len(first_page) == 2

    second_page = notes_crud.list_default_document_notes(
        filters={"search": marker}, limit=2, offset=2, conn=conn
    )
    assert len(second_page) == 1
    # The two pages must not overlap.
    assert {row["id"] for row in first_page}.isdisjoint({row["id"] for row in second_page})


def test_count_default_document_notes_uses_the_same_predicate(migrated_sqlite):
    conn = migrated_sqlite
    marker = _unique("count")
    for index in range(3):
        notes_crud.add_default_document_note(f"{marker}_{index}", "fr", f"Note {index}.", conn=conn)

    total = notes_crud.count_default_document_notes(filters={"search": marker}, conn=conn)
    assert total == 3

    page = notes_crud.list_default_document_notes(filters={"search": marker}, limit=2, conn=conn)
    assert len(page) == 2
    assert total > len(page)


def test_list_default_document_notes_filters_by_language(migrated_sqlite):
    conn = migrated_sqlite
    marker = _unique("lang")
    notes_crud.add_default_document_note(f"{marker}_fr", "fr", "Note FR.", conn=conn)
    notes_crud.add_default_document_note(f"{marker}_en", "en", "Note EN.", conn=conn)

    french = notes_crud.list_default_document_notes(
        filters={"search": marker, "language_code": "fr"}, conn=conn
    )
    assert len(french) == 1
    assert french[0]["language_code"] == "fr"
