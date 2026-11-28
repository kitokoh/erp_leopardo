"""
Tests of the media manager, run against a real Alembic-migrated database.

Why they were rewritten
-----------------------
The previous version built its own schema with ``initialize_database()`` and
imported ``core.config`` (a path that does not exist — the module is
``app.core.config``), so the file failed at import and none of its tests ever
ran. It also asserted behaviour the module could not deliver: the operations
layer queried ``MediaItems`` / ``MediaItemTags`` / ``Tags``, three tables that
do not exist in the schema (the real ones are ``media_items`` and ``tags``, and
tags are a JSON column on the row), and it called ``.cursor()`` on a SQLAlchemy
``Session``.

The tests below drive the module against the migrated schema, which is what
makes them meaningful: they fail if the module drifts from the real database
again.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/test_media_manager.py -q
"""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import uuid

import pytest
from PIL import Image

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


@pytest.fixture(scope="module")
def media_env(tmp_path_factory):
    """
    A migrated database plus the media/download directories the module writes to.

    The engine is initialised through the shared ``app.db.connection`` helper, so
    the module under test and the test share one engine — the same wiring the API
    uses at startup.
    """
    workdir = tmp_path_factory.mktemp("media")
    db_path = str(workdir / "media_test.db")
    media_path = str(workdir / "media_files")
    download_path = str(workdir / "downloads")

    env = os.environ.copy()
    env["ALEMBIC_DATABASE_URL"] = f"sqlite:///{db_path}"
    env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=PROJECT_ROOT, env=env, check=True, capture_output=True,
    )

    os.makedirs(media_path, exist_ok=True)
    os.makedirs(download_path, exist_ok=True)

    from app.core.config import CONFIG
    # ``CONFIG`` is a plain dict, not an object with a ``.data`` attribute.
    CONFIG["database_path"] = db_path
    CONFIG["media_files_base_path"] = media_path
    CONFIG["default_download_path"] = download_path

    from app.db import connection
    connection.initialize_engine_and_session(
        {"database_type": "sqlite", "database_path": db_path}
    )

    # The media module reads its paths at import time, so they are patched here
    # rather than only in CONFIG.
    from app.media_manager import operations
    operations.MEDIA_FILES_BASE_PATH = media_path
    operations.DEFAULT_DOWNLOAD_PATH = download_path

    yield {
        "db_path": db_path,
        "media_path": media_path,
        "download_path": download_path,
    }

    shutil.rmtree(media_path, ignore_errors=True)
    shutil.rmtree(download_path, ignore_errors=True)


@pytest.fixture(scope="module")
def test_users(media_env):
    """Two real users, created through the users CRUD on the migrated schema."""
    from app.db import connection
    from app.db.cruds.users import users_crud

    session = connection.get_db_connection()
    try:
        # ``users.role_id`` is a foreign key onto ``roles``; the migration creates
        # the table but seeds no row, so one is inserted here.
        from sqlalchemy import text
        session.execute(
            text("INSERT OR IGNORE INTO roles (role_id, role_name) VALUES (1, 'Administrator')")
        )
        session.commit()

        user1_id = users_crud.add_user(
            session, username=f"media_uploader_1_{uuid.uuid4().hex[:6]}",
            password="password1", role_id=1,
            full_name="Media Uploader One", email=f"m1_{uuid.uuid4().hex[:6]}@test.com",
        )
        user2_id = users_crud.add_user(
            session, username=f"media_uploader_2_{uuid.uuid4().hex[:6]}",
            password="password2", role_id=1,
            full_name="Media Uploader Two", email=f"m2_{uuid.uuid4().hex[:6]}@test.com",
        )
        assert user1_id and user2_id, "the users CRUD could not create the test users"
    finally:
        session.close()

    yield user1_id, user2_id


@pytest.fixture()
def dummy_files(tmp_path):
    """A real PNG and a real (tiny) MP4, so metadata extraction has something to read."""
    image_path = str(tmp_path / "dummy_image.png")
    Image.new("RGB", (60, 30), color="red").save(image_path)

    video_path = str(tmp_path / "dummy_video.mp4")
    # A one-frame video written with OpenCV: the module extracts metadata with
    # cv2, and an empty file would make that extraction fail.
    import cv2
    import numpy as np
    writer = cv2.VideoWriter(video_path, cv2.VideoWriter_fourcc(*"mp4v"), 1.0, (32, 32))
    writer.write(np.zeros((32, 32, 3), dtype="uint8"))
    writer.release()

    yield image_path, video_path


def test_models_to_dict_from_dict():
    """The in-memory round-trip, and the raw-database-row shape."""
    from app.media_manager import models

    video_metadata = {"duration": "10:00", "resolution": "1080p"}
    video = models.VideoItem(
        id="v1", title="Video 1", description="Desc v1", filepath="v1.mp4",
        tags=["tag1", "tag2"], thumbnail_path=".thumbnails/v1.jpg", metadata=video_metadata,
    )
    video_dict = video.to_dict()
    assert video_dict["metadata"] == video_metadata
    reconstructed_video = models.MediaItem.from_dict(video_dict)
    assert video == reconstructed_video
    assert reconstructed_video.metadata == video_metadata

    # A raw ``media_items`` row: snake_case columns, JSON tags as text.
    row = {
        "media_item_id": "v1db", "title": "Video DB", "description": "Desc DB",
        "item_type": "video", "filepath": "v1db.mp4",
        "tags": json.dumps(["db", "test"]),
        "thumbnail_path": ".thumbnails/v1db.jpg",
        "media_metadata": json.dumps(video_metadata),
    }
    reconstructed_from_row = models.MediaItem.from_dict(row)
    assert isinstance(reconstructed_from_row, models.VideoItem)
    assert reconstructed_from_row.metadata == video_metadata
    assert sorted(reconstructed_from_row.tags) == ["db", "test"]


@pytest.mark.asyncio
async def test_add_media(media_env, test_users, dummy_files):
    from app.media_manager import models, operations

    user1_id, _ = test_users
    image_path, video_path = dummy_files

    video = await operations.add_video(
        "Async Test Video", "A test video for DB.", video_path,
        uploader_user_id=user1_id, tags=["tutorial", "testing"],
        metadata={"source": "test_camera", "quality": "high"},
    )
    assert isinstance(video, models.VideoItem)
    assert video.metadata.get("source") == "test_camera"
    assert sorted(video.tags) == ["testing", "tutorial"]

    image = await operations.add_image(
        "Async Test Image", "A test image for DB.", image_path,
        uploader_user_id=user1_id, tags=["nature", "testing"],
        metadata={"user_caption": "A beautiful test image"},
    )
    assert isinstance(image, models.ImageItem)
    assert image.metadata.get("user_caption") == "A beautiful test image"
    assert "width" in image.metadata
    assert image.metadata.get("format") == "PNG"


@pytest.mark.asyncio
async def test_list_media(media_env, test_users, dummy_files):
    from app.media_manager import operations

    user1_id, user2_id = test_users
    image_path, video_path = dummy_files

    v1 = await operations.add_video(
        "Video Alpha", "Desc video alpha", video_path,
        uploader_user_id=user1_id, tags=["catX", "videoTag"],
    )
    await operations.add_image(
        "Image Beta", "Desc image beta", image_path,
        uploader_user_id=user2_id, tags=["catY", "imageTag"],
    )

    all_items = operations.list_media()
    assert len(all_items) >= 2

    listed = next(i for i in all_items if i.id == v1.id)
    assert sorted(listed.tags) == ["catx", "videotag"]

    # The tag filter used to join two tables that do not exist.
    tagged = operations.list_media(filter_tags=["catx"])
    assert [i.id for i in tagged] == [v1.id]

    by_uploader = operations.list_media(filter_by_uploader_id=user2_id)
    assert all(i.id != v1.id for i in by_uploader)


@pytest.mark.asyncio
async def test_search_media(media_env, test_users, dummy_files):
    from app.media_manager import operations

    user1_id, _ = test_users
    _, video_path = dummy_files

    created = await operations.add_video(
        "Alpha Search User1", "Journey to alpha point.", video_path,
        uploader_user_id=user1_id, tags=["adventureS"],
    )
    results = operations.search_media(query="Alpha Search User1")
    assert len(results) == 1
    assert results[0].id == created.id


@pytest.mark.asyncio
async def test_download_media(media_env, test_users, dummy_files):
    from app.media_manager import operations

    user1_id, _ = test_users
    _, video_path = dummy_files
    download_path = media_env["download_path"]

    video = await operations.add_video(
        "Download Vid Async", "Vid to download", video_path,
        uploader_user_id=user1_id, tags=["download", "videoAsync"],
    )
    link = operations.add_link(
        "Download Link Async", "Link to save", "http://download-async.example.com",
        uploader_user_id=user1_id, tags=["download", "linkAsync"],
    )

    downloaded = await operations.download_selected_media(
        [video.id, link.id], download_path
    )
    assert len(downloaded) == 2

    links_file = os.path.join(download_path, "downloaded_links.txt")
    assert links_file in downloaded
    with open(links_file, "r", encoding="utf-8") as handle:
        assert "http://download-async.example.com" in handle.read()
