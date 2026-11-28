"""
Tests for app/db/cruds/misc/asset_media_links_crud.py.

These tests used to build their own schema in memory with PascalCase table names
(``CompanyAssets``, ``MediaItems``, ``AssetMediaLinks``) and a hand-written
``UNIQUE (asset_id, display_order)``. The real tables are snake_case
(``company_assets``, ``media_items``, ``asset_media_links``) and, until
migration ``a3c7e9b1d5f2``, carried **no** uniqueness constraint at all — so the
tests were asserting behaviour the application never had, against a schema the
application never used.

They now run against a real, migrated SQLite database (Alembic head) and the
real CRUD signatures, so they exercise the same schema the application ships.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/db/test_asset_media_links_crud.py -q
"""

import os
import subprocess
import sys
import uuid
from datetime import datetime, timezone

import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


@pytest.fixture(scope="module")
def conn(tmp_path_factory):
    """A raw sqlite3 connection to a freshly migrated database."""
    db_path = str(tmp_path_factory.mktemp("asset_media_links") / "test.db")
    env = os.environ.copy()
    env["ALEMBIC_DATABASE_URL"] = f"sqlite:///{db_path}"
    env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=PROJECT_ROOT, env=env, check=True, capture_output=True,
    )

    from app.db.connection import get_raw_sqlite_connection
    connection = get_raw_sqlite_connection(db_path)
    yield connection
    connection.close()


@pytest.fixture()
def crud():
    # The module exposes a ready-made *instance* (``asset_media_links_crud``),
    # not module-level functions: the previous test called
    # ``asset_media_links_crud.link_media_to_asset(...)`` on the module object
    # and hit ``AttributeError``.
    from app.db.cruds.misc.asset_media_links_crud import asset_media_links_crud
    return asset_media_links_crud


@pytest.fixture()
def assets_crud():
    from app.db.cruds.misc import company_assets_crud
    return company_assets_crud


@pytest.fixture()
def sample_asset_id(conn, assets_crud):
    """One asset, created through the real CRUD."""
    asset_id = assets_crud.add_asset(
        {
            "asset_name": "Test Asset for Media",
            "asset_type": "Equipment",
            "current_status": "In Use",
            "serial_number": f"SN-MEDIA-{uuid.uuid4().hex[:8]}",
        },
        conn=conn,
    )
    assert asset_id is not None, "Setup: could not create the sample asset"
    return asset_id


@pytest.fixture()
def media_item_ids(conn):
    """Three media items: two to link, one left unlinked."""
    now_iso = datetime.now(timezone.utc).isoformat()
    ids = []
    for index, (title, item_type) in enumerate(
        [("Test Media 1 (Image)", "image"), ("Test Media 2 (Video)", "video"),
         ("Test Media 3 (Doc)", "document")],
        start=1,
    ):
        media_item_id = str(uuid.uuid4())
        conn.execute(
            """INSERT INTO media_items
                   (media_item_id, title, item_type, uploader_user_id,
                    created_at, updated_at, thumbnail_path)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (media_item_id, title, item_type, f"user{index}", now_iso, now_iso,
             f"/thumb/{item_type}{index}.jpg"),
        )
        ids.append(media_item_id)
    conn.commit()
    return ids


@pytest.fixture(autouse=True)
def clean_links(conn):
    """Each test starts from an empty link table."""
    conn.execute("DELETE FROM asset_media_links")
    conn.commit()


def test_link_media_to_asset_success(conn, crud, sample_asset_id, media_item_ids):
    link_id = crud.link_media_to_asset(
        sample_asset_id, media_item_ids[0], 0, "Alt text 1", conn=conn
    )
    assert link_id is not None

    fetched = crud.get_media_link_by_link_id(link_id, conn=conn)
    assert fetched is not None
    assert fetched["asset_id"] == sample_asset_id
    assert fetched["media_item_id"] == media_item_ids[0]
    assert fetched["display_order"] == 0
    assert fetched["alt_text"] == "Alt text 1"
    assert fetched["created_at"] is not None


def test_link_media_to_asset_fk_constraints(conn, crud, sample_asset_id, media_item_ids):
    # Non-existent asset_id
    assert crud.link_media_to_asset(
        str(uuid.uuid4()), media_item_ids[0], conn=conn
    ) is None, "Linking should fail with a non-existent asset_id."

    # Non-existent media_item_id
    assert crud.link_media_to_asset(
        sample_asset_id, str(uuid.uuid4()), conn=conn
    ) is None, "Linking should fail with a non-existent media_item_id."


def test_link_media_to_asset_unique_constraints(conn, crud, sample_asset_id, media_item_ids):
    # First link at position 0.
    assert crud.link_media_to_asset(
        sample_asset_id, media_item_ids[0], 0, conn=conn
    ) is not None

    # Same (asset_id, media_item_id) pair, different position: refused.
    assert crud.link_media_to_asset(
        sample_asset_id, media_item_ids[0], 1, conn=conn
    ) is None, "Linking should fail for a duplicate (asset_id, media_item_id) pair."

    # Different media item, same position: refused.
    assert crud.link_media_to_asset(
        sample_asset_id, media_item_ids[1], 0, conn=conn
    ) is None, "Linking should fail for a duplicate (asset_id, display_order) pair."


def test_get_media_links_for_asset(conn, crud, sample_asset_id, media_item_ids):
    crud.link_media_to_asset(sample_asset_id, media_item_ids[1], 1, "Video", conn=conn)
    crud.link_media_to_asset(sample_asset_id, media_item_ids[0], 0, "Image", conn=conn)

    links = crud.get_media_links_for_asset(sample_asset_id, conn=conn)
    assert len(links) == 2
    # Ordered by display_order ASC, with the joined media columns.
    assert links[0]["media_item_id"] == media_item_ids[0]
    assert links[0]["display_order"] == 0
    assert links[0]["media_title"] == "Test Media 1 (Image)"
    assert links[0]["media_item_type"] == "image"
    assert links[0]["media_thumbnail_path"] == "/thumb/image1.jpg"

    assert links[1]["media_item_id"] == media_item_ids[1]
    assert links[1]["display_order"] == 1
    assert links[1]["media_title"] == "Test Media 2 (Video)"
    assert links[1]["media_item_type"] == "video"


def test_get_media_links_for_asset_no_links(conn, crud, assets_crud):
    asset_id = assets_crud.add_asset(
        {
            "asset_name": "No Media Asset",
            "asset_type": "Fixture",
            "current_status": "Installed",
            "serial_number": f"SN-NOLINK-{uuid.uuid4().hex[:8]}",
        },
        conn=conn,
    )
    assert crud.get_media_links_for_asset(asset_id, conn=conn) == []


def test_get_media_link_by_ids(conn, crud, sample_asset_id, media_item_ids):
    crud.link_media_to_asset(sample_asset_id, media_item_ids[0], conn=conn)
    link = crud.get_media_link_by_ids(sample_asset_id, media_item_ids[0], conn=conn)
    assert link is not None
    assert link["asset_id"] == sample_asset_id
    assert link["media_item_id"] == media_item_ids[0]


def test_get_media_link_by_link_id(conn, crud, sample_asset_id, media_item_ids):
    link_id = crud.link_media_to_asset(sample_asset_id, media_item_ids[0], conn=conn)
    link = crud.get_media_link_by_link_id(link_id, conn=conn)
    assert link is not None
    assert link["link_id"] == link_id


def test_update_media_link(conn, crud, sample_asset_id, media_item_ids):
    link_id = crud.link_media_to_asset(
        sample_asset_id, media_item_ids[0], 0, "Old Alt", conn=conn
    )
    assert crud.update_media_link(link_id, display_order=5, alt_text="New Alt", conn=conn)

    fetched = crud.get_media_link_by_link_id(link_id, conn=conn)
    assert fetched["display_order"] == 5
    assert fetched["alt_text"] == "New Alt"


def test_update_media_link_non_existent(conn, crud):
    assert not crud.update_media_link(99999, display_order=1, conn=conn)


def test_update_media_link_unique_display_order_conflict(conn, crud, sample_asset_id, media_item_ids):
    crud.link_media_to_asset(sample_asset_id, media_item_ids[0], 0, conn=conn)
    link_id_2 = crud.link_media_to_asset(sample_asset_id, media_item_ids[1], 1, conn=conn)

    # Moving link 2 onto position 0 (already taken by link 1) must be refused.
    # The CRUD contract is a boolean, not an exception: ``update_media_link``
    # catches the IntegrityError and reports failure, so the caller (the asset
    # gallery) can show a message instead of crashing.
    assert crud.update_media_link(link_id_2, display_order=0, conn=conn) is False

    link2_data = crud.get_media_link_by_link_id(link_id_2, conn=conn)
    assert link2_data["display_order"] == 1, "Display order must not change on conflict."


def test_unlink_media_from_asset(conn, crud, sample_asset_id, media_item_ids):
    link_id = crud.link_media_to_asset(sample_asset_id, media_item_ids[0], conn=conn)
    assert crud.get_media_link_by_link_id(link_id, conn=conn) is not None

    assert crud.unlink_media_from_asset(link_id, conn=conn)
    assert crud.get_media_link_by_link_id(link_id, conn=conn) is None


def test_unlink_media_by_ids(conn, crud, sample_asset_id, media_item_ids):
    crud.link_media_to_asset(sample_asset_id, media_item_ids[0], conn=conn)
    assert crud.get_media_link_by_ids(sample_asset_id, media_item_ids[0], conn=conn) is not None

    assert crud.unlink_media_by_ids(sample_asset_id, media_item_ids[0], conn=conn)
    assert crud.get_media_link_by_ids(sample_asset_id, media_item_ids[0], conn=conn) is None


def test_unlink_all_media_from_asset(conn, crud, sample_asset_id, media_item_ids):
    crud.link_media_to_asset(sample_asset_id, media_item_ids[0], 0, conn=conn)
    crud.link_media_to_asset(sample_asset_id, media_item_ids[1], 1, conn=conn)
    assert len(crud.get_media_links_for_asset(sample_asset_id, conn=conn)) == 2

    assert crud.unlink_all_media_from_asset(sample_asset_id, conn=conn)
    assert crud.get_media_links_for_asset(sample_asset_id, conn=conn) == []


def test_update_asset_media_display_orders(conn, crud, sample_asset_id, media_item_ids):
    crud.link_media_to_asset(sample_asset_id, media_item_ids[0], 0, conn=conn)
    crud.link_media_to_asset(sample_asset_id, media_item_ids[1], 1, conn=conn)
    crud.link_media_to_asset(sample_asset_id, media_item_ids[2], 2, conn=conn)

    new_order = [media_item_ids[2], media_item_ids[0], media_item_ids[1]]
    assert crud.update_asset_media_display_orders(sample_asset_id, new_order, conn=conn)

    links = crud.get_media_links_for_asset(sample_asset_id, conn=conn)
    assert len(links) == 3
    assert links[0]["media_item_id"] == media_item_ids[2]
    assert links[0]["display_order"] == 0
    assert links[1]["media_item_id"] == media_item_ids[0]
    assert links[1]["display_order"] == 1
    assert links[2]["media_item_id"] == media_item_ids[1]
    assert links[2]["display_order"] == 2
