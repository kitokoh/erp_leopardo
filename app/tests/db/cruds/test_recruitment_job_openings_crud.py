"""
Tests for ``recruitment_job_openings_crud``.

The previous version built its own schema by hand — ``Users``,
``StatusSettings`` and ``JobOpenings``, all PascalCase — and inserted into them.
The application's tables are ``users``, ``status_settings`` and
``job_openings``, so the CRUD's real INSERT hit a table that did not exist and
``add_job_opening`` returned ``None``.

These tests run against a real, migrated SQLite database (Alembic head).

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/db/cruds/test_recruitment_job_openings_crud.py -q
"""

import uuid
from datetime import datetime, timedelta

import pytest
import sqlite3

from app.db.cruds.recruitment.recruitment_job_openings_crud import add_job_opening
from app.tests.db.alembic_db import migrated_sqlite  # noqa: F401 - fixture


@pytest.fixture()
def seeded(migrated_sqlite):
    """A migrated database with the user and status a job opening needs."""
    conn = migrated_sqlite
    now = datetime.now().isoformat()

    user_id = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO users (user_id, username, email, hashed_password, full_name, is_active, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
        (user_id, f"recruiter_{user_id[:6]}", f"{user_id[:6]}@example.com", "x", "Recruiter", now, now),
    )

    conn.execute(
        "INSERT INTO status_settings (status_name, status_type) VALUES (?, ?)",
        ("Open", "JobOpening"),
    )
    status_id = conn.execute(
        "SELECT status_id FROM status_settings WHERE status_name = 'Open' AND status_type = 'JobOpening'"
    ).fetchone()[0]

    conn.commit()
    return conn, user_id, status_id


def test_add_job_opening_minimal(seeded):
    conn, user_id, status_id = seeded

    new_id = add_job_opening(
        {
            "title": "Minimal Test Job",
            "status_id": status_id,
            "created_by_user_id": user_id,
            "closing_date": (datetime.now().date() + timedelta(days=1)).isoformat(),
        },
        conn=conn,
    )

    assert new_id is not None
    assert isinstance(new_id, str)

    row = conn.execute(
        "SELECT title, status_id, created_by_user_id FROM job_openings WHERE job_opening_id = ?",
        (new_id,),
    ).fetchone()
    assert row is not None
    assert row["title"] == "Minimal Test Job"
    assert row["status_id"] == status_id
    assert row["created_by_user_id"] == user_id


def test_add_job_opening_with_description_and_department(seeded):
    conn, user_id, status_id = seeded

    new_id = add_job_opening(
        {
            "title": "Senior Machinist",
            "description": "Operate the CNC line.",
            "status_id": status_id,
            "department_id": None,
            "created_by_user_id": user_id,
            "closing_date": (datetime.now().date() + timedelta(days=30)).isoformat(),
        },
        conn=conn,
    )

    assert new_id is not None
    row = conn.execute(
        "SELECT description, closing_date FROM job_openings WHERE job_opening_id = ?", (new_id,)
    ).fetchone()
    assert row["description"] == "Operate the CNC line."
    assert row["closing_date"] is not None


def test_add_job_opening_without_title_is_accepted_by_the_schema(seeded):
    """
    ``job_openings.title`` is NULLABLE in the migrations, so the insert succeeds
    even with no title.

    This is a schema weakness, not a CRUD bug: the API layer is what rejects a
    missing title. The test pins the current behaviour so a future NOT NULL
    migration is a deliberate, visible change.
    """
    conn, user_id, status_id = seeded

    result = add_job_opening(
        {"status_id": status_id, "created_by_user_id": user_id}, conn=conn
    )

    assert result is not None
    row = conn.execute(
        "SELECT title FROM job_openings WHERE job_opening_id = ?", (result,)
    ).fetchone()
    assert row["title"] is None
