"""
Tests for ``app/db/cruds/misc/experience_crud.py``.

The previous version built its own schema with PascalCase table names
(``Experiences``, ``ExperienceRelatedEntities``, ``ExperienceMedia``,
``ExperienceTags``) and called ``initialize_database()`` with no argument. It
could not run against the real database.

These tests run against a real, migrated SQLite database (Alembic head), with
foreign keys ON.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/db/cruds/test_experience_crud.py -q
"""

import uuid

from app.db.cruds.misc import experience_crud
from app.tests.db.alembic_db import migrated_sqlite  # noqa: F401 - fixture


def _unique(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def _create_media_item(conn):
    media_item_id = str(uuid.uuid4())
    conn.execute(
        """
        INSERT INTO media_items (media_item_id, title, item_type, created_at)
        VALUES (?, ?, 'image', datetime('now'))
        """,
        (media_item_id, f"Média {media_item_id[:8]}"),
    )
    conn.commit()
    return media_item_id


def _create_tag(conn):
    cursor = conn.execute(
        "INSERT INTO tags (tag_name) VALUES (?)", (f"tag_{uuid.uuid4().hex[:8]}",)
    )
    conn.commit()
    return cursor.lastrowid


def test_add_and_get_experience(migrated_sqlite):
    conn = migrated_sqlite
    experience_id = experience_crud.add_experience(
        {"title": "Chantier naval", "description": "Réalisation 2024", "type": "projet"}, conn=conn
    )
    assert experience_id is not None

    experience = experience_crud.get_experience_by_id(experience_id, conn=conn)
    assert experience is not None
    assert experience["title"] == "Chantier naval"
    assert experience["type"] == "projet"


def test_get_all_experiences(migrated_sqlite):
    conn = migrated_sqlite
    first = _unique("Projet A")
    second = _unique("Projet B")
    experience_crud.add_experience({"title": first}, conn=conn)
    experience_crud.add_experience({"title": second}, conn=conn)

    titles = {row["title"] for row in experience_crud.get_all_experiences(conn=conn)}
    assert first in titles
    assert second in titles


def test_get_all_experiences_filters_and_paginates_in_sql(migrated_sqlite):
    conn = migrated_sqlite
    marker = _unique("type")
    for index in range(3):
        experience_crud.add_experience({"title": f"Projet {index}", "type": marker}, conn=conn)

    filtered = experience_crud.get_all_experiences(filters={"type": marker}, conn=conn)
    assert len(filtered) == 3

    page = experience_crud.get_all_experiences(filters={"type": marker}, limit=2, offset=0, conn=conn)
    assert len(page) == 2

    second_page = experience_crud.get_all_experiences(filters={"type": marker}, limit=2, offset=2, conn=conn)
    assert len(second_page) == 1


def test_update_experience(migrated_sqlite):
    conn = migrated_sqlite
    experience_id = experience_crud.add_experience({"title": "Avant"}, conn=conn)

    assert experience_crud.update_experience(experience_id, {"title": "Après"}, conn=conn) is True
    assert experience_crud.get_experience_by_id(experience_id, conn=conn)["title"] == "Après"


def test_delete_experience(migrated_sqlite):
    conn = migrated_sqlite
    experience_id = experience_crud.add_experience({"title": "À supprimer"}, conn=conn)

    assert experience_crud.delete_experience(experience_id, conn=conn) is True
    assert experience_crud.get_experience_by_id(experience_id, conn=conn) is None


def test_add_and_get_related_entities(migrated_sqlite):
    conn = migrated_sqlite
    experience_id = experience_crud.add_experience({"title": "Avec entités"}, conn=conn)

    link_id = experience_crud.add_experience_related_entity(
        experience_id, "client", str(uuid.uuid4()), conn=conn
    )
    assert link_id is not None

    related = experience_crud.get_related_entities_for_experience(experience_id, conn=conn)
    assert len(related) == 1
    assert related[0]["entity_type"] == "client"


def test_remove_related_entity(migrated_sqlite):
    conn = migrated_sqlite
    experience_id = experience_crud.add_experience({"title": "Entité à retirer"}, conn=conn)
    link_id = experience_crud.add_experience_related_entity(
        experience_id, "client", str(uuid.uuid4()), conn=conn
    )

    assert experience_crud.remove_experience_related_entity(link_id, conn=conn) is True
    assert experience_crud.get_related_entities_for_experience(experience_id, conn=conn) == []


def test_add_and_get_experience_media(migrated_sqlite):
    conn = migrated_sqlite
    experience_id = experience_crud.add_experience({"title": "Avec média"}, conn=conn)
    media_item_id = _create_media_item(conn)

    link_id = experience_crud.add_experience_media(experience_id, media_item_id, conn=conn)
    assert link_id is not None

    media = experience_crud.get_media_for_experience(experience_id, conn=conn)
    assert len(media) == 1
    assert media[0]["media_item_id"] == media_item_id


def test_add_and_get_experience_tags(migrated_sqlite):
    conn = migrated_sqlite
    experience_id = experience_crud.add_experience({"title": "Avec tag"}, conn=conn)
    tag_id = _create_tag(conn)

    link_id = experience_crud.add_experience_tag(experience_id, tag_id, conn=conn)
    assert link_id is not None

    tags = experience_crud.get_tags_for_experience(experience_id, conn=conn)
    assert len(tags) == 1
    assert tags[0]["tag_id"] == tag_id
