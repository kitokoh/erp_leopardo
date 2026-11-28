"""
Tests for ``app/db/cruds/misc/transporters_crud.py``.

The previous version built its own schema with a PascalCase ``Transporters``
table and columns the migrations never create (``is_deleted``, ``deleted_at``),
then called ``initialize_database()`` with no argument. It could not run against
the real database.

These tests run against a real, migrated SQLite database (Alembic head).

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/db/test_transporters_crud.py -q
"""

import uuid

from app.db.cruds.misc import transporters_crud
from app.tests.db.alembic_db import migrated_sqlite  # noqa: F401 - fixture


def _unique(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def test_add_and_get_transporter_with_location_and_cargo(migrated_sqlite):
    conn = migrated_sqlite
    name = _unique("Transports Durand")

    transporter_id = transporters_crud.add_transporter(
        {
            "name": name,
            "contact_person": "M. Durand",
            "phone": "+33 1 23 45 67 89",
            "email": "contact@durand.test",
            "address": "12 rue des Camions",
            "service_area": "Île-de-France",
            "latitude": 48.8566,
            "longitude": 2.3522,
            "current_cargo": "Palettes",
        },
        conn=conn,
    )
    assert transporter_id is not None

    transporter = transporters_crud.get_transporter_by_id(transporter_id, conn=conn)
    assert transporter is not None
    assert transporter["name"] == name
    assert transporter["service_area"] == "Île-de-France"
    assert transporter["current_cargo"] == "Palettes"
    assert transporter["latitude"] == 48.8566


def test_add_transporter_minimal_data(migrated_sqlite):
    conn = migrated_sqlite
    name = _unique("Minimal")

    transporter_id = transporters_crud.add_transporter({"name": name}, conn=conn)
    assert transporter_id is not None

    transporter = transporters_crud.get_transporter_by_id(transporter_id, conn=conn)
    assert transporter["name"] == name
    assert transporter["contact_person"] is None


def test_add_transporter_requires_a_name(migrated_sqlite):
    conn = migrated_sqlite
    assert transporters_crud.add_transporter({"phone": "0102030405"}, conn=conn) is None


def test_update_transporter_location_and_cargo(migrated_sqlite):
    conn = migrated_sqlite
    transporter_id = transporters_crud.add_transporter(
        {"name": _unique("À mettre à jour"), "service_area": "Normandie"}, conn=conn
    )

    assert transporters_crud.update_transporter(
        transporter_id,
        {"service_area": "Bretagne", "current_cargo": "Céréales", "latitude": 48.1},
        conn=conn,
    ) is True

    transporter = transporters_crud.get_transporter_by_id(transporter_id, conn=conn)
    assert transporter["service_area"] == "Bretagne"
    assert transporter["current_cargo"] == "Céréales"
    assert transporter["latitude"] == 48.1


def test_get_all_transporters_includes_new_fields(migrated_sqlite):
    conn = migrated_sqlite
    name = _unique("Listé")
    transporters_crud.add_transporter(
        {"name": name, "service_area": "Occitanie", "current_cargo": "Vrac"}, conn=conn
    )

    transporters = transporters_crud.get_all_transporters(conn=conn)
    match = [row for row in transporters if row["name"] == name]
    assert len(match) == 1
    assert match[0]["service_area"] == "Occitanie"
    assert match[0]["current_cargo"] == "Vrac"


def test_delete_transporter(migrated_sqlite):
    conn = migrated_sqlite
    transporter_id = transporters_crud.add_transporter({"name": _unique("À supprimer")}, conn=conn)

    assert transporters_crud.delete_transporter(transporter_id, conn=conn) is True
    assert transporters_crud.get_transporter_by_id(transporter_id, conn=conn) is None


def test_update_non_existent_transporter(migrated_sqlite):
    conn = migrated_sqlite
    assert transporters_crud.update_transporter(
        str(uuid.uuid4()), {"service_area": "Nulle part"}, conn=conn
    ) is False


def test_get_non_existent_transporter(migrated_sqlite):
    conn = migrated_sqlite
    assert transporters_crud.get_transporter_by_id(str(uuid.uuid4()), conn=conn) is None
