"""
Tests for ``app/db/cruds/products/item_locations_crud.py``.

The previous version was unusable: it patched ``db.init_schema.config`` (an
attribute that no longer exists), defined ``_initialize_database_for_test``
twice, put a ``yield`` inside a plain function, and hand-built PascalCase tables
(``ItemLocations``, ``InternalStockItems``) with columns the migrations never
create. Every test errored at setup with
``AttributeError: <module 'db.init_schema'> does not have the attribute 'config'``.

These tests run against a real, migrated SQLite database (Alembic head) and the
real table names (``item_locations``, ``item_storage_locations``,
``internal_stock_items``). Foreign keys are ON, so the ``ON DELETE CASCADE``
behaviour the tests assert is genuinely exercised.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/db/cruds/test_item_locations_crud.py -q
"""

import uuid

import pytest

from app.db.cruds.products import internal_stock_items_crud, item_locations_crud
from app.tests.db.alembic_db import migrated_sqlite  # noqa: F401 - fixture

TEST_ITEM_CODE = "TSI001"


@pytest.fixture()
def db_conn(migrated_sqlite):
    """
    A migrated connection holding one internal stock item.

    ``item_storage_locations.item_id`` is a real foreign key to
    ``internal_stock_items.item_id``, so the item must exist before a link can
    point at it. The item is created through the CRUD under test's sibling
    module, which is also how the GUI creates it.
    """
    result = internal_stock_items_crud.add_item(
        {"item_name": "Test Stock Item", "item_code": TEST_ITEM_CODE, "unit_of_measure": "pcs"},
        conn=migrated_sqlite,
    )
    assert result["success"], f"Failed to seed test item: {result.get('error')}"

    global TEST_ITEM_ID
    TEST_ITEM_ID = result["id"]
    return migrated_sqlite


# The tests reference ``TEST_ITEM_ID`` as a module-level name (they were written
# that way), so it is a plain global set by the fixture rather than a fixture of
# its own — a fixture with that name would shadow the global and the tests would
# receive the fixture function object instead of the id.
TEST_ITEM_ID = None


# --- ItemLocations Tests ---

def test_add_item_location(db_conn):
    data = {"location_name": "Shelf A1", "location_type": "Shelf", "description": "Top shelf"}
    result = item_locations_crud.add_item_location(data, conn=db_conn)
    assert result['success']
    assert 'location_id' in result['data']
    loc_id = result['data']['location_id']

    retrieved = item_locations_crud.get_item_location_by_id(loc_id, conn=db_conn)
    assert retrieved['success']
    assert retrieved['data']['location_name'] == "Shelf A1"
    assert retrieved['data']['location_type'] == "Shelf"

def test_add_item_location_with_parent(db_conn):
    parent_data = {"location_name": "Cupboard A", "location_type": "Cupboard"}
    parent_result = item_locations_crud.add_item_location(parent_data, conn=db_conn)
    assert parent_result['success']
    parent_id = parent_result['data']['location_id']

    child_data = {"location_name": "Shelf C1", "location_type": "Shelf", "parent_location_id": parent_id}
    child_result = item_locations_crud.add_item_location(child_data, conn=db_conn)
    assert child_result['success']
    child_id = child_result['data']['location_id']

    retrieved_child = item_locations_crud.get_item_location_by_id(child_id, conn=db_conn)
    assert retrieved_child['success']
    assert retrieved_child['data']['parent_location_id'] == parent_id

def test_get_item_location_non_existent(db_conn):
    result = item_locations_crud.get_item_location_by_id(str(uuid.uuid4()), conn=db_conn)
    assert not result['success']
    assert "not found" in result['error'].lower()

def test_get_item_locations_by_parent_id(db_conn):
    # Add parent and children
    p_res = item_locations_crud.add_item_location({"location_name": "Area 51"}, conn=db_conn)
    parent_id = p_res['data']['location_id']
    item_locations_crud.add_item_location({"location_name": "Hangar 1", "parent_location_id": parent_id}, conn=db_conn)
    item_locations_crud.add_item_location({"location_name": "Hangar 2", "parent_location_id": parent_id}, conn=db_conn)
    # Add a top-level one
    item_locations_crud.add_item_location({"location_name": "Main Office"}, conn=db_conn)

    children = item_locations_crud.get_item_locations_by_parent_id(parent_id, conn=db_conn)
    assert children['success']
    assert len(children['data']) == 2

    top_level = item_locations_crud.get_item_locations_by_parent_id(None, conn=db_conn)
    assert top_level['success']
    # Includes "Area 51" and "Main Office" plus any from previous tests due to function scope db
    # This highlights the need for careful test isolation or more specific assertions.
    # For now, check if it's at least 2 (Area 51, Main Office).
    assert len(top_level['data']) >= 2


def test_get_all_item_locations(db_conn):
    item_locations_crud.add_item_location({"location_name": "Zone X", "location_type": "Zone"}, conn=db_conn)
    item_locations_crud.add_item_location({"location_name": "Zone Y", "location_type": "Zone"}, conn=db_conn)

    all_locs = item_locations_crud.get_all_item_locations(conn=db_conn)
    assert all_locs['success']
    assert len(all_locs['data']) >= 2 # Check against known additions + previous

    typed_locs = item_locations_crud.get_all_item_locations(location_type="Zone", conn=db_conn)
    assert typed_locs['success']
    assert len(typed_locs['data']) >= 2
    for loc in typed_locs['data']:
        if loc['location_name'] in ["Zone X", "Zone Y"]: # Only check relevant ones
             assert loc['location_type'] == "Zone"


def test_update_item_location(db_conn):
    add_result = item_locations_crud.add_item_location({"location_name": "Old Name"}, conn=db_conn)
    loc_id = add_result['data']['location_id']

    update_data = {"location_name": "New Name", "description": "Updated description"}
    update_result = item_locations_crud.update_item_location(loc_id, update_data, conn=db_conn)
    assert update_result['success']

    retrieved = item_locations_crud.get_item_location_by_id(loc_id, conn=db_conn)['data']
    assert retrieved['location_name'] == "New Name"
    assert retrieved['description'] == "Updated description"
    assert retrieved['updated_at'] > retrieved['created_at']

def test_delete_item_location(db_conn):
    # Location to be deleted
    loc_res = item_locations_crud.add_item_location({"location_name": "To Delete"}, conn=db_conn)
    loc_id_to_delete = loc_res['data']['location_id']

    # Link an item to it (ensure ON DELETE CASCADE for ItemStorageLocations is tested)
    isl_data = {"item_id": TEST_ITEM_ID, "location_id": loc_id_to_delete, "quantity": 10}
    item_locations_crud.link_item_to_location(isl_data, conn=db_conn) # Use refactored method

    # Check it's linked
    links = item_locations_crud.get_locations_for_item(TEST_ITEM_ID, conn=db_conn)['data'] # Use refactored method
    assert any(link['location_id'] == loc_id_to_delete for link in links)

    delete_result = item_locations_crud.delete_item_location(loc_id_to_delete, conn=db_conn)
    assert delete_result['success']

    get_deleted_result = item_locations_crud.get_item_location_by_id(loc_id_to_delete, conn=db_conn)
    assert not get_deleted_result['success'] # Should not be found

    # Verify ItemStorageLocations link is gone due to CASCADE
    links_after_delete = item_locations_crud.get_locations_for_item(TEST_ITEM_ID, conn=db_conn)['data'] # Use refactored method
    assert not any(link['location_id'] == loc_id_to_delete for link in links_after_delete)


def test_delete_item_location_with_children_prevention(db_conn):
    parent_res = item_locations_crud.add_item_location({"location_name": "Parent With Child"}, conn=db_conn)
    parent_id = parent_res['data']['location_id']
    item_locations_crud.add_item_location({"location_name": "Child Present", "parent_location_id": parent_id}, conn=db_conn)

    delete_result = item_locations_crud.delete_item_location(parent_id, conn=db_conn)
    assert not delete_result['success']
    assert "child locations" in delete_result['error']

def test_get_full_location_path_str(db_conn):
    l1 = item_locations_crud.add_item_location({"location_name": "Root"}, conn=db_conn)['data']
    l2 = item_locations_crud.add_item_location({"location_name": "Branch", "parent_location_id": l1['location_id']}, conn=db_conn)['data']
    l3 = item_locations_crud.add_item_location({"location_name": "Leaf", "parent_location_id": l2['location_id']}, conn=db_conn)['data']

    path_l3 = item_locations_crud.get_full_location_path_str(l3['location_id'], conn=db_conn)
    assert path_l3['success']
    assert path_l3['data'] == "Root > Branch > Leaf"

    path_l1 = item_locations_crud.get_full_location_path_str(l1['location_id'], conn=db_conn)
    assert path_l1['success']
    assert path_l1['data'] == "Root"

    path_non_existent = item_locations_crud.get_full_location_path_str(str(uuid.uuid4()), conn=db_conn)
    assert not path_non_existent['success']


# --- ItemStorageLocations Tests (Formerly ProductStorageLocations) ---

def test_link_item_to_location(db_conn): # Renamed
    loc_res = item_locations_crud.add_item_location({"location_name": "Link Test Loc"}, conn=db_conn)['data']
    loc_id = loc_res['location_id']

    link_data = {"item_id": TEST_ITEM_ID, "location_id": loc_id, "quantity": 50, "notes": "Initial stock"} # Use TEST_ITEM_ID
    link_result = item_locations_crud.link_item_to_location(link_data, conn=db_conn) # Use refactored method
    assert link_result['success']
    isl_id = link_result['data']['item_storage_location_id'] # Check for new PK name

    retrieved_link = item_locations_crud.get_item_storage_location_by_id(isl_id, conn=db_conn)['data'] # Use refactored method
    assert retrieved_link['item_id'] == TEST_ITEM_ID
    assert retrieved_link['location_id'] == loc_id
    assert retrieved_link['quantity'] == 50
    assert retrieved_link['notes'] == "Initial stock"

def test_link_item_to_location_duplicate(db_conn): # Renamed
    loc_res = item_locations_crud.add_item_location({"location_name": "Duplicate Link Loc"}, conn=db_conn)['data']
    loc_id = loc_res['location_id']
    link_data = {"item_id": TEST_ITEM_ID, "location_id": loc_id, "quantity": 10}
    item_locations_crud.link_item_to_location(link_data, conn=db_conn) # First link

    duplicate_link_result = item_locations_crud.link_item_to_location(link_data, conn=db_conn) # Second attempt
    assert not duplicate_link_result['success']
    assert "already linked" in duplicate_link_result['error']


def test_get_locations_for_item(db_conn): # Renamed
    loc1 = item_locations_crud.add_item_location({"location_name": "ItemLoc 1"}, conn=db_conn)['data'] # Renamed for clarity
    loc2 = item_locations_crud.add_item_location({"location_name": "ItemLoc 2"}, conn=db_conn)['data'] # Renamed for clarity
    item_locations_crud.link_item_to_location({"item_id": TEST_ITEM_ID, "location_id": loc1['location_id'], "quantity": 5}, conn=db_conn)
    item_locations_crud.link_item_to_location({"item_id": TEST_ITEM_ID, "location_id": loc2['location_id'], "quantity": 10}, conn=db_conn)

    item_locs = item_locations_crud.get_locations_for_item(TEST_ITEM_ID, conn=db_conn) # Use refactored method
    assert item_locs['success']
    # Adjust count based on exact items linked in this test, assuming fresh TEST_ITEM_ID per function run if fixture recreates it
    # If TEST_ITEM_ID is session-scoped and not cleaned, this count might be higher.
    # For now, assuming it will find at least these 2 for this specific TEST_ITEM_ID.
    # A more robust check would be to create a NEW item_id here for this specific test.
    current_test_item_links = [l for l in item_locs['data'] if l['item_id'] == TEST_ITEM_ID]
    assert len(current_test_item_links) >= 2

    found_loc_ids = [l['location_id'] for l in current_test_item_links]
    assert loc1['location_id'] in found_loc_ids
    assert loc2['location_id'] in found_loc_ids
    for item_detail in current_test_item_links: # Renamed loop var
        if item_detail['location_id'] == loc1['location_id']: assert item_detail['quantity'] == 5
        if item_detail['location_id'] == loc2['location_id']: assert item_detail['quantity'] == 10


def test_get_items_in_location(db_conn): # Renamed
    loc_res = item_locations_crud.add_item_location({"location_name": "ItemsInLoc Test"}, conn=db_conn)['data']
    loc_id = loc_res['location_id']

    # Add another item for variety
    item2_data = {"item_name": "Test Stock Item 2", "item_code": "TSI002"}
    item2_res = internal_stock_items_crud.add_item(item2_data, conn=db_conn) # Use internal_stock_items_crud
    item2_id = item2_res['id']

    item_locations_crud.link_item_to_location({"item_id": TEST_ITEM_ID, "location_id": loc_id, "quantity": 7}, conn=db_conn)
    item_locations_crud.link_item_to_location({"item_id": item2_id, "location_id": loc_id, "quantity": 13}, conn=db_conn)

    items_in_loc = item_locations_crud.get_items_in_location(loc_id, conn=db_conn) # Use refactored method
    assert items_in_loc['success']
    assert len(items_in_loc['data']) == 2

    found_item_ids = [i['item_id'] for i in items_in_loc['data']] # Check item_id
    assert TEST_ITEM_ID in found_item_ids
    assert item2_id in found_item_ids
    for item_detail in items_in_loc['data']: # Renamed loop var
        if item_detail['item_id'] == TEST_ITEM_ID:
            assert item_detail['quantity'] == 7
            assert item_detail['item_name'] == "Test Stock Item" # Verify join with InternalStockItems
        if item_detail['item_id'] == item2_id:
            assert item_detail['quantity'] == 13
            assert item_detail['item_name'] == "Test Stock Item 2"


def test_update_item_in_location(db_conn): # Renamed
    loc_id = item_locations_crud.add_item_location({"location_name": "UpdateItemLoc"}, conn=db_conn)['data']['location_id']
    link_res = item_locations_crud.link_item_to_location({"item_id": TEST_ITEM_ID, "location_id": loc_id, "quantity": 20}, conn=db_conn)
    isl_id = link_res['data']['item_storage_location_id']

    update_payload = {"quantity": 25, "notes": "Stock count updated"}
    update_res = item_locations_crud.update_item_in_location(isl_id, update_payload, conn=db_conn) # Use refactored method
    assert update_res['success']

    updated_link = item_locations_crud.get_item_storage_location_by_id(isl_id, conn=db_conn)['data'] # Use refactored method
    assert updated_link['quantity'] == 25
    assert updated_link['notes'] == "Stock count updated"

def test_unlink_item_from_location(db_conn): # Renamed
    loc_id = item_locations_crud.add_item_location({"location_name": "UnlinkTestItemLoc"}, conn=db_conn)['data']['location_id'] # Renamed for clarity
    link_res = item_locations_crud.link_item_to_location({"item_id": TEST_ITEM_ID, "location_id": loc_id, "quantity": 1}, conn=db_conn)
    isl_id = link_res['data']['item_storage_location_id']

    unlink_res = item_locations_crud.unlink_item_from_location(isl_id, conn=db_conn) # Use refactored method
    assert unlink_res['success']

    check_link = item_locations_crud.get_item_storage_location_by_id(isl_id, conn=db_conn) # Use refactored method
    assert not check_link['success']

def test_unlink_item_from_specific_location(db_conn): # Renamed
    loc_id = item_locations_crud.add_item_location({"location_name": "UnlinkSpecificItemLoc"}, conn=db_conn)['data']['location_id'] # Renamed
    item_locations_crud.link_item_to_location({"item_id": TEST_ITEM_ID, "location_id": loc_id, "quantity": 1}, conn=db_conn)

    unlink_res = item_locations_crud.unlink_item_from_specific_location(TEST_ITEM_ID, loc_id, conn=db_conn) # Use refactored method
    assert unlink_res['success']

    check_link = item_locations_crud.get_item_in_specific_location(TEST_ITEM_ID, loc_id, conn=db_conn)['data'] # Use refactored method
    assert check_link is None


def test_get_item_in_specific_location(db_conn): # Renamed
    loc_id = item_locations_crud.add_item_location({"location_name": "GetItemSpecificLoc"}, conn=db_conn)['data']['location_id'] # Renamed
    item_locations_crud.link_item_to_location({"item_id": TEST_ITEM_ID, "location_id": loc_id, "quantity": 77}, conn=db_conn)

    link_details = item_locations_crud.get_item_in_specific_location(TEST_ITEM_ID, loc_id, conn=db_conn) # Use refactored method
    assert link_details['success']
    assert link_details['data'] is not None
    assert link_details['data']['quantity'] == 77

    non_existent_link = item_locations_crud.get_item_in_specific_location(TEST_ITEM_ID, str(uuid.uuid4()), conn=db_conn) # Random location
    assert non_existent_link['success']
    assert non_existent_link['data'] is None
