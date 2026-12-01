import sqlite3
import uuid
from datetime import datetime, timezone
import logging
from ..generic_crud import _manage_conn

logger = logging.getLogger(__name__)

@_manage_conn
def add_asset(asset_data: dict, conn: sqlite3.Connection = None) -> str | None:
    """Adds a new asset to the CompanyAssets table."""
    required_fields = ['asset_name', 'asset_type', 'current_status']
    if not all(field in asset_data for field in required_fields):
        logger.error(f"Missing one or more required fields: {required_fields}")
        return None

    asset_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    asset = {
        'asset_id': asset_id,
        'asset_name': asset_data['asset_name'],
        'asset_type': asset_data['asset_type'],
        'serial_number': asset_data.get('serial_number'),
        'description': asset_data.get('description'),
        'purchase_date': asset_data.get('purchase_date'),
        'purchase_value': asset_data.get('purchase_value'),
        'current_status': asset_data['current_status'],
        'notes': asset_data.get('notes'),
        'created_at': now,
        'updated_at': now,
        'is_deleted': 0,
        'deleted_at': None
    }

    columns = ', '.join(asset.keys())
    placeholders = ', '.join('?' for _ in asset)
    sql = f"INSERT INTO company_assets ({columns}) VALUES ({placeholders})"

    try:
        cursor = conn.cursor()
        cursor.execute(sql, tuple(asset.values()))
        return asset_id
    except sqlite3.IntegrityError:
        # Re-raised on purpose: the API turns a duplicate serial number into a
        # 409 by inspecting this exception. Swallowing it here made that branch
        # unreachable and the client got a generic 500 instead of "duplicate
        # serial number".
        raise
    except sqlite3.Error as e:
        logger.error(f"Error adding asset: {e}")
        return None

@_manage_conn
def get_asset_by_id(asset_id: str, include_deleted: bool = False, conn: sqlite3.Connection = None) -> dict | None:
    """Fetches an asset by its ID."""
    query = "SELECT * FROM company_assets WHERE asset_id = ?"
    params = [asset_id]
    if not include_deleted:
        query += " AND is_deleted = 0"

    cursor = conn.cursor()
    cursor.execute(query, tuple(params))
    row = cursor.fetchone()
    return dict(row) if row else None

def _build_asset_where(filters: dict = None, include_deleted: bool = False) -> tuple[str, list]:
    """
    Builds the ``WHERE`` clause shared by the listing and the count.

    One builder for both is what makes ``total`` trustworthy: the count and the
    page can never drift apart because they are built from the same predicate.
    """
    conditions = []
    params = []

    if filters:
        # Simplified filtering for this example
        if 'asset_type' in filters:
            conditions.append("asset_type = ?")
            params.append(filters['asset_type'])
        if 'current_status' in filters:
            conditions.append("current_status = ?")
            params.append(filters['current_status'])
        # `serial_number` and `is_deleted` are part of the public filter contract
        # (the assets API and the camera widget both pass them). They used to be
        # silently ignored, so filtering by serial number returned every asset
        # and the camera list also showed soft-deleted cameras.
        if 'serial_number' in filters:
            conditions.append("serial_number = ?")
            params.append(filters['serial_number'])
        if 'is_deleted' in filters:
            conditions.append("is_deleted = ?")
            params.append(filters['is_deleted'])

    if not include_deleted and 'is_deleted' not in (filters or {}):
        conditions.append("is_deleted = 0")

    where = (" WHERE " + " AND ".join(conditions)) if conditions else ""
    return where, params


@_manage_conn
def get_all_assets(filters: dict = None, limit: int = None, offset: int = 0, include_deleted: bool = False, conn: sqlite3.Connection = None) -> list[dict]:
    """Fetches assets with optional filtering, pagination, and soft delete handling."""
    base_query = "SELECT * FROM company_assets"
    where, params = _build_asset_where(filters=filters, include_deleted=include_deleted)
    base_query += where + " ORDER BY created_at DESC"

    if limit is not None:
        base_query += " LIMIT ?"
        params.append(limit)
    if offset is not None and offset > 0:
        base_query += " OFFSET ?"
        params.append(offset)

    cursor = conn.cursor()
    cursor.execute(base_query, tuple(params))
    return [dict(row) for row in cursor.fetchall()]


@_manage_conn
def count_assets(filters: dict = None, include_deleted: bool = False, conn: sqlite3.Connection = None) -> int:
    """Number of assets matching ``filters``, before pagination."""
    query = "SELECT COUNT(*) FROM company_assets"
    where, params = _build_asset_where(filters=filters, include_deleted=include_deleted)
    query += where

    cursor = conn.cursor()
    cursor.execute(query, tuple(params))
    row = cursor.fetchone()
    return int(row[0]) if row else 0

@_manage_conn
def update_asset(asset_id: str, data: dict, conn: sqlite3.Connection = None) -> bool:
    """Updates an existing asset."""
    if not data:
        return False

    data['updated_at'] = datetime.now(timezone.utc).isoformat()
    if 'is_deleted' in data:
        if data['is_deleted'] == 1 and 'deleted_at' not in data:
            data['deleted_at'] = data['updated_at']
        elif data['is_deleted'] == 0:
            data['deleted_at'] = None

    valid_columns = ['asset_name', 'asset_type', 'serial_number', 'description', 'purchase_date', 'purchase_value', 'current_status', 'notes', 'updated_at', 'is_deleted', 'deleted_at']
    to_set = {k: v for k, v in data.items() if k in valid_columns}
    if not to_set: return False

    set_clauses = [f"{k} = ?" for k in to_set.keys()]
    params_list = list(to_set.values())
    params_list.append(asset_id)
    sql = f"UPDATE company_assets SET {', '.join(set_clauses)} WHERE asset_id = ?"

    try:
        cursor = conn.cursor()
        cursor.execute(sql, tuple(params_list))
        return cursor.rowcount > 0
    except sqlite3.Error as e:
        logger.error(f"Error updating asset {asset_id}: {e}")
        return False

@_manage_conn
def delete_asset(asset_id: str, conn: sqlite3.Connection = None) -> bool:
    """Soft deletes an asset."""
    now_iso = datetime.now(timezone.utc).isoformat()
    data_to_update = {
        'is_deleted': 1,
        'deleted_at': now_iso,
    }
    return update_asset(asset_id, data_to_update, conn=conn)


# `app/api/assets.py` calls `company_assets_crud.get_assets(...)`, a name this
# module never defined: the assets list endpoint raised
# `AttributeError: module ... has no attribute 'get_assets'` and answered 500.
# The function is the same listing, so it is exposed under both names.
get_assets = get_all_assets


__all__ = [
    "add_asset",
    "get_asset_by_id",
    "get_all_assets",
    "get_assets",
    "count_assets",
    "update_asset",
    "delete_asset",
]
