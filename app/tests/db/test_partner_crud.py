"""
Tests for app/db/cruds/misc/partners_crud.py.

The previous version of this file could not run at all:

* it imported ``from app.db import init_schema`` and ``from core import config``,
  two modules that do not exist in this project, so collection failed;
* it created its own ``Partners`` / ``PartnerCategories`` / ``PartnerContacts``
  tables with PascalCase names and a ``partner_type`` column, while the real
  schema (Alembic head) uses snake_case names;
* it called ``add_partner_category("Old Name", conn=...)`` positionally, while
  the function takes a dict (or a name plus a separate ``description``).

The tests now run against a real, migrated SQLite database and the real
signatures, so they exercise the same schema the application uses.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/db/test_partner_crud.py -q
"""

import os
import subprocess
import sys
import uuid
from datetime import datetime, timedelta

import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


@pytest.fixture(scope="module")
def conn(tmp_path_factory):
    """A raw sqlite3 connection to a freshly migrated database."""
    db_path = str(tmp_path_factory.mktemp("partners") / "test.db")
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
    from app.db.cruds.misc import partners_crud
    return partners_crud


@pytest.fixture(autouse=True)
def clean_tables(conn):
    """Each test starts from empty partner tables."""
    for table in (
        "partner_interactions", "partner_documents", "partner_contacts",
        "partner_category_link", "partners", "partner_categories",
    ):
        conn.execute(f"DELETE FROM {table}")
    conn.commit()
    yield


def _partner(name="Test Partner", **overrides):
    data = {
        "partner_name": name,
        "email": f"{uuid.uuid4().hex[:8]}@partner.test",
        "phone": "0102030405",
        "status": "Active",
    }
    data.update(overrides)
    return data


# --------------------------------------------------------------------------- #
# Partner categories
# --------------------------------------------------------------------------- #
def test_add_and_get_partner_category(conn, crud):
    category_id = crud.add_partner_category(
        {"category_name": "Fournisseurs", "description": "Suppliers"}, conn=conn
    )
    assert category_id is not None

    category = crud.get_partner_category_by_id(category_id, conn=conn)
    assert category["category_name"] == "Fournisseurs"
    assert category["description"] == "Suppliers"

    by_name = crud.get_partner_category_by_name("Fournisseurs", conn=conn)
    assert by_name["partner_category_id"] == category_id


def test_add_partner_category_accepts_a_plain_name(conn, crud):
    """The dialog passes a bare name; the CRUD must accept both forms."""
    category_id = crud.add_partner_category("Clients", conn=conn)
    assert category_id is not None
    assert crud.get_partner_category_by_id(category_id, conn=conn)["category_name"] == "Clients"


def test_add_partner_category_is_idempotent_on_name(conn, crud):
    first = crud.add_partner_category({"category_name": "Unique"}, conn=conn)
    second = crud.add_partner_category({"category_name": "Unique"}, conn=conn)
    assert first == second


def test_update_partner_category(conn, crud):
    category_id = crud.add_partner_category({"category_name": "Old"}, conn=conn)

    assert crud.update_partner_category(
        category_id, {"category_name": "New", "description": "Updated"}, conn=conn
    ) is True

    category = crud.get_partner_category_by_id(category_id, conn=conn)
    assert category["category_name"] == "New"
    assert category["description"] == "Updated"


def test_delete_partner_category(conn, crud):
    category_id = crud.add_partner_category({"category_name": "To Delete"}, conn=conn)

    assert crud.delete_partner_category(category_id, conn=conn) is True
    assert crud.get_partner_category_by_id(category_id, conn=conn) is None


def test_get_all_partner_categories(conn, crud):
    crud.add_partner_category({"category_name": "Cat 1"}, conn=conn)
    crud.add_partner_category({"category_name": "Cat 2"}, conn=conn)

    categories = crud.get_all_partner_categories(conn=conn)
    assert sorted(c["category_name"] for c in categories) == ["Cat 1", "Cat 2"]


# --------------------------------------------------------------------------- #
# Partners
# --------------------------------------------------------------------------- #
def test_add_and_get_partner(conn, crud):
    start = datetime.utcnow().strftime("%Y-%m-%d")
    end = (datetime.utcnow() + timedelta(days=365)).strftime("%Y-%m-%d")

    partner_id = crud.add_partner(_partner(
        "Test Partner Inc.",
        email="contact@partnerinc.com",
        website_url="http://partner.example.com",
        partner_type="Supplier",
        collaboration_start_date=start,
        collaboration_end_date=end,
    ), conn=conn)

    assert partner_id is not None
    uuid.UUID(partner_id)  # must be a valid UUID string

    partner = crud.get_partner_by_id(partner_id, conn=conn)
    assert partner["partner_name"] == "Test Partner Inc."
    assert partner["email"] == "contact@partnerinc.com"
    assert partner["status"] == "Active"
    assert partner["website_url"] == "http://partner.example.com"
    assert partner["partner_type"] == "Supplier"
    assert partner["collaboration_start_date"] == start
    assert partner["collaboration_end_date"] == end

    by_email = crud.get_partner_by_email("contact@partnerinc.com", conn=conn)
    assert by_email["partner_id"] == partner_id


def test_add_partner_requires_a_name(conn, crud):
    assert crud.add_partner({"email": "noname@partner.test"}, conn=conn) is None


def test_update_partner(conn, crud):
    partner_id = crud.add_partner(_partner("Old Partner"), conn=conn)

    assert crud.update_partner(partner_id, {
        "partner_name": "New Partner",
        "phone": "555-0123",
        "status": "Inactive",
        "website_url": "http://new.example.com",
    }, conn=conn) is True

    partner = crud.get_partner_by_id(partner_id, conn=conn)
    assert partner["partner_name"] == "New Partner"
    assert partner["phone"] == "555-0123"
    assert partner["status"] == "Inactive"
    assert partner["website_url"] == "http://new.example.com"


def test_update_partner_with_no_valid_field_returns_false(conn, crud):
    partner_id = crud.add_partner(_partner("Untouched"), conn=conn)
    assert crud.update_partner(partner_id, {"not_a_column": 1}, conn=conn) is False


def test_delete_partner(conn, crud):
    partner_id = crud.add_partner(_partner("Delete Me"), conn=conn)

    assert crud.delete_partner(partner_id, conn=conn) is True
    assert crud.get_partner_by_id(partner_id, conn=conn) is None


def test_get_all_partners_with_filters(conn, crud):
    crud.add_partner(_partner("Alpha", status="Active"), conn=conn)
    crud.add_partner(_partner("Bravo", status="Inactive"), conn=conn)

    everything = crud.get_all_partners(conn=conn)
    assert len(everything) == 2

    active = crud.get_all_partners(filters={"status": "Active"}, conn=conn)
    assert [p["partner_name"] for p in active] == ["Alpha"]


# --------------------------------------------------------------------------- #
# Partner <-> category link
# --------------------------------------------------------------------------- #
def test_link_and_unlink_partner_to_category(conn, crud):
    partner_id = crud.add_partner(_partner("Linked Partner"), conn=conn)
    category_id = crud.add_partner_category({"category_name": "Linked Cat"}, conn=conn)

    assert crud.link_partner_to_category(partner_id, category_id, conn=conn) is True

    categories = crud.get_categories_for_partner(partner_id, conn=conn)
    assert [c["partner_category_id"] for c in categories] == [category_id]

    partners = crud.get_partners_in_category(category_id, conn=conn)
    assert [p["partner_id"] for p in partners] == [partner_id]

    # Linking twice is idempotent.
    assert crud.link_partner_to_category(partner_id, category_id, conn=conn) is True

    assert crud.unlink_partner_from_category(partner_id, category_id, conn=conn) is True
    assert crud.get_categories_for_partner(partner_id, conn=conn) == []
    assert crud.get_partners_in_category(category_id, conn=conn) == []


# --------------------------------------------------------------------------- #
# Partner contacts
# --------------------------------------------------------------------------- #
def test_add_and_get_partner_contact(conn, crud):
    partner_id = crud.add_partner(_partner("Contact Partner"), conn=conn)

    link_id = crud.add_partner_contact(partner_id, {
        "displayName": "John Doe",
        "email": "john@partner.test",
        "phone": "111",
        "position": "Sales",
        "is_primary": True,
    }, conn=conn)
    assert link_id is not None

    contact = crud.get_partner_contact_by_id(link_id, conn=conn)
    assert contact["displayName"] == "John Doe"
    assert contact["partner_id"] == partner_id
    assert contact["is_primary"] in (1, True)


def test_add_partner_contact_requires_a_name(conn, crud):
    partner_id = crud.add_partner(_partner("No Name Contact"), conn=conn)
    assert crud.add_partner_contact(partner_id, {"email": "x@y.test"}, conn=conn) is None


def test_get_contacts_for_partner(conn, crud):
    partner_id = crud.add_partner(_partner("Multi Contacts"), conn=conn)
    crud.add_partner_contact(partner_id, {"displayName": "Jane"}, conn=conn)
    crud.add_partner_contact(partner_id, {"displayName": "Mike"}, conn=conn)

    contacts = crud.get_contacts_for_partner(partner_id, conn=conn)
    assert sorted(c["displayName"] for c in contacts) == ["Jane", "Mike"]


def test_update_partner_contact(conn, crud):
    partner_id = crud.add_partner(_partner("Update Contact"), conn=conn)
    link_id = crud.add_partner_contact(
        partner_id, {"displayName": "Old Contact", "position": "Intern"}, conn=conn
    )

    assert crud.update_partner_contact(link_id, {
        "displayName": "New Contact", "position": "Manager", "is_primary": True,
    }, conn=conn) is True

    contact = crud.get_partner_contact_by_id(link_id, conn=conn)
    assert contact["displayName"] == "New Contact"
    assert contact["position"] == "Manager"
    assert contact["is_primary"] in (1, True)


def test_delete_partner_contact(conn, crud):
    partner_id = crud.add_partner(_partner("Delete Contact"), conn=conn)
    link_id = crud.add_partner_contact(partner_id, {"displayName": "Gone"}, conn=conn)

    assert crud.delete_partner_contact(link_id, conn=conn) is True
    assert crud.get_partner_contact_by_id(link_id, conn=conn) is None


def test_delete_contacts_for_partner(conn, crud):
    partner_id = crud.add_partner(_partner("Delete All Contacts"), conn=conn)
    crud.add_partner_contact(partner_id, {"displayName": "C1"}, conn=conn)
    crud.add_partner_contact(partner_id, {"displayName": "C2"}, conn=conn)

    assert crud.delete_contacts_for_partner(partner_id, conn=conn) is True
    assert crud.get_contacts_for_partner(partner_id, conn=conn) == []


# --------------------------------------------------------------------------- #
# Partner documents
# --------------------------------------------------------------------------- #
def test_add_and_get_partner_document(conn, crud):
    partner_id = crud.add_partner(_partner("Doc Partner"), conn=conn)

    document_id = crud.add_partner_document({
        "partner_id": partner_id,
        "document_name": "Contrat.pdf",
        "file_path_relative": "partners/contrat.pdf",
        "document_type": "Contract",
        "description": "Signed contract",
    }, conn=conn)
    assert document_id is not None

    documents = crud.get_documents_for_partner(partner_id, conn=conn)
    assert len(documents) == 1
    assert documents[0]["document_name"] == "Contrat.pdf"
    assert documents[0]["document_type"] == "Contract"

    fetched = crud.get_partner_document_by_id(document_id, conn=conn)
    assert fetched["file_path_relative"] == "partners/contrat.pdf"


def test_add_partner_document_requires_its_fields(conn, crud):
    partner_id = crud.add_partner(_partner("Incomplete Doc"), conn=conn)
    assert crud.add_partner_document(
        {"partner_id": partner_id, "document_name": "No path"}, conn=conn
    ) is None


def test_delete_partner_document(conn, crud):
    partner_id = crud.add_partner(_partner("Delete Doc"), conn=conn)
    document_id = crud.add_partner_document({
        "partner_id": partner_id,
        "document_name": "ToDelete.pdf",
        "file_path_relative": "partners/todelete.pdf",
    }, conn=conn)

    assert crud.delete_partner_document(document_id, conn=conn) is True
    assert crud.get_documents_for_partner(partner_id, conn=conn) == []


# --------------------------------------------------------------------------- #
# Partner interactions
# --------------------------------------------------------------------------- #
def test_add_and_get_partner_interaction(conn, crud):
    partner_id = crud.add_partner(_partner("Interaction Partner"), conn=conn)
    today = datetime.utcnow().strftime("%Y-%m-%d")

    interaction_id = crud.add_partner_interaction({
        "partner_id": partner_id,
        "interaction_date": today,
        "interaction_type": "Call",
        "notes": "Discussed the next order.",
    }, conn=conn)
    assert interaction_id is not None
    uuid.UUID(interaction_id)

    interactions = crud.get_interactions_for_partner(partner_id, conn=conn)
    assert len(interactions) == 1
    assert interactions[0]["interaction_id"] == interaction_id
    assert interactions[0]["interaction_type"] == "Call"
    assert interactions[0]["notes"] == "Discussed the next order."


def test_add_partner_interaction_requires_its_fields(conn, crud):
    partner_id = crud.add_partner(_partner("Bad Interaction"), conn=conn)
    assert crud.add_partner_interaction(
        {"partner_id": partner_id, "interaction_type": "Call"}, conn=conn
    ) is None


def test_update_partner_interaction(conn, crud):
    partner_id = crud.add_partner(_partner("Update Interaction"), conn=conn)
    interaction_id = crud.add_partner_interaction({
        "partner_id": partner_id,
        "interaction_date": (datetime.utcnow() - timedelta(days=1)).strftime("%Y-%m-%d"),
        "interaction_type": "Meeting",
        "notes": "First contact.",
    }, conn=conn)

    today = datetime.utcnow().strftime("%Y-%m-%d")
    assert crud.update_partner_interaction(interaction_id, {
        "interaction_date": today,
        "interaction_type": "Follow-up Email",
        "notes": "Sent the quote.",
    }, conn=conn) is True

    interaction = crud.get_interactions_for_partner(partner_id, conn=conn)[0]
    assert interaction["interaction_date"] == today
    assert interaction["interaction_type"] == "Follow-up Email"
    assert interaction["notes"] == "Sent the quote."


def test_delete_partner_interaction(conn, crud):
    partner_id = crud.add_partner(_partner("Delete Interaction"), conn=conn)
    interaction_id = crud.add_partner_interaction({
        "partner_id": partner_id,
        "interaction_date": datetime.utcnow().strftime("%Y-%m-%d"),
        "interaction_type": "Call",
    }, conn=conn)

    assert crud.delete_partner_interaction(interaction_id, conn=conn) is True
    assert crud.get_interactions_for_partner(partner_id, conn=conn) == []
    assert crud.delete_partner_interaction(str(uuid.uuid4()), conn=conn) is False


def test_get_interactions_for_partner_is_ordered_by_date_desc(conn, crud):
    partner_id = crud.add_partner(_partner("Ordered Interactions"), conn=conn)
    today = datetime.utcnow()

    for offset, label in ((2, "Oldest"), (0, "Newest"), (1, "Middle")):
        crud.add_partner_interaction({
            "partner_id": partner_id,
            "interaction_date": (today - timedelta(days=offset)).strftime("%Y-%m-%d"),
            "interaction_type": label,
        }, conn=conn)

    interactions = crud.get_interactions_for_partner(partner_id, conn=conn)
    assert [i["interaction_type"] for i in interactions] == ["Newest", "Middle", "Oldest"]
