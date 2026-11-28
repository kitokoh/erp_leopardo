"""
CRUD operations for the ``internal_stock_items`` table.

What was wrong
--------------
This module was written against a table that does not exist. It inserted into
``manufacturer``, ``supplier``, ``current_stock_level``, ``custom_fields``,
``is_deleted`` and ``deleted_at`` — none of which the migrated schema has (the
real columns are ``item_name``, ``item_code``, ``category``, ``description``,
``quantity``, ``unit_of_measure``). Every ``add_item`` therefore failed with
``no such column``, and the failure was swallowed into
``{'success': False, 'error': ...}``, so the stock module looked like it worked
while persisting nothing.

It also could not be called at all: ``_manage_conn`` passes ``conn`` as a
keyword argument, while each method declared it as the *first positional*
parameter, so ``add_item(data, conn=conn)`` raised
``TypeError: got multiple values for argument 'conn'``. ``conn`` is now
keyword-only with a default, which is what the decorator expects.

Soft delete
-----------
The schema has no ``is_deleted`` / ``deleted_at`` column, so ``delete_item`` is a
real ``DELETE``. Nothing else in the application references a stock row, so
there is no history to preserve; inventing a soft-delete column would have meant
a migration for a behaviour no caller asks for.

The public surface (function names and the ``{'success': ..., 'id': ...}``
return shape) is unchanged, so the desktop callers keep working.
"""

import logging
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from ..generic_crud import _manage_conn, object_to_dict

logger = logging.getLogger(__name__)

# Columns a caller may write. Anything else in a payload is ignored, so a caller
# cannot set ``created_at`` / ``updated_at`` directly.
_WRITABLE_FIELDS = (
    "item_name",
    "item_code",
    "category",
    "description",
    "quantity",
    "unit_of_measure",
)


class InternalStockItemsCRUD:
    """CRUD operations for the ``internal_stock_items`` table."""

    @_manage_conn
    def add_item(self, item_data: Dict[str, Any], conn=None) -> Dict[str, Any]:
        """
        Adds a new internal stock item.

        Args:
            item_data: the item's details. Required key: ``item_name``.
            conn: managed by the decorator.

        Returns:
            ``{'success': True, 'id': <item_id>}`` or
            ``{'success': False, 'error': <message>}``.
        """
        if not item_data.get("item_name"):
            return {"success": False, "error": "Item name is required."}

        item_id = str(uuid.uuid4())
        now = datetime.utcnow().isoformat()

        sql = """
            INSERT INTO internal_stock_items (
                item_id, item_name, item_code, category, description,
                quantity, unit_of_measure, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        params = (
            item_id,
            item_data["item_name"],
            item_data.get("item_code"),
            item_data.get("category"),
            item_data.get("description"),
            item_data.get("quantity"),
            item_data.get("unit_of_measure"),
            now,
            now,
        )
        try:
            conn.execute(sql, params)
            logger.info("Internal stock item added: %s - %s", item_id, item_data["item_name"])
            return {"success": True, "id": item_id}
        except Exception as exc:  # sqlite3.IntegrityError included
            message = str(exc)
            if "UNIQUE" in message.upper() and "item_code" in message:
                return {
                    "success": False,
                    "error": f"Item code '{item_data.get('item_code')}' already exists.",
                }
            logger.error("Error adding internal stock item: %s", exc, exc_info=True)
            return {"success": False, "error": f"Database error: {exc}"}

    @_manage_conn
    def get_item_by_id(self, item_id: str, conn=None) -> Optional[Dict[str, Any]]:
        """Fetches an item by its ``item_id``, or ``None``."""
        try:
            cursor = conn.execute(
                "SELECT * FROM internal_stock_items WHERE item_id = ?", (item_id,)
            )
            row = cursor.fetchone()
            return object_to_dict(row) if row else None
        except Exception as exc:
            logger.error("Error getting stock item %s: %s", item_id, exc, exc_info=True)
            return None

    @_manage_conn
    def get_item_by_code(self, item_code: str, conn=None) -> Optional[Dict[str, Any]]:
        """Fetches an item by its unique ``item_code``, or ``None``."""
        try:
            cursor = conn.execute(
                "SELECT * FROM internal_stock_items WHERE item_code = ?", (item_code,)
            )
            row = cursor.fetchone()
            return object_to_dict(row) if row else None
        except Exception as exc:
            logger.error("Error getting stock item by code %s: %s", item_code, exc, exc_info=True)
            return None

    @_manage_conn
    def get_items(
        self,
        filters: Optional[Dict[str, Any]] = None,
        limit: Optional[int] = None,
        offset: int = 0,
        conn=None,
    ) -> List[Dict[str, Any]]:
        """
        Lists items with optional filtering and pagination.

        Filters and the page window are part of the query (``WHERE`` /
        ``LIMIT`` / ``OFFSET``), so a large stock costs one page of rows.

        Valid filter keys: ``category`` (exact), ``item_name`` (partial),
        ``item_code`` (exact).
        """
        sql = "SELECT * FROM internal_stock_items"
        where_clauses: List[str] = []
        params: List[Any] = []

        if filters:
            if filters.get("category"):
                where_clauses.append("category = ?")
                params.append(filters["category"])
            if filters.get("item_name"):
                where_clauses.append("item_name LIKE ?")
                params.append(f"%{filters['item_name']}%")
            if filters.get("item_code"):
                where_clauses.append("item_code = ?")
                params.append(filters["item_code"])

        if where_clauses:
            sql += " WHERE " + " AND ".join(where_clauses)

        sql += " ORDER BY item_name ASC"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
            if offset > 0:
                sql += " OFFSET ?"
                params.append(offset)
        elif offset > 0:
            # SQLite needs a LIMIT before an OFFSET; -1 means "no limit".
            sql += " LIMIT -1 OFFSET ?"
            params.append(offset)

        try:
            cursor = conn.execute(sql, tuple(params))
            return [object_to_dict(row) for row in cursor.fetchall()]
        except Exception as exc:
            logger.error("Error listing stock items: %s", exc, exc_info=True)
            return []

    @_manage_conn
    def update_item(self, item_id: str, update_data: Dict[str, Any], conn=None) -> Dict[str, Any]:
        """
        Updates an existing item.

        Returns ``{'success': True}`` or ``{'success': False, 'error': ...}``.
        """
        fields_to_update: List[str] = []
        values: List[Any] = []

        for key, value in update_data.items():
            if key in _WRITABLE_FIELDS:
                fields_to_update.append(f"{key} = ?")
                values.append(value)

        if not fields_to_update:
            return {"success": False, "error": "No valid fields provided for update."}

        fields_to_update.append("updated_at = ?")
        values.append(datetime.utcnow().isoformat())
        values.append(item_id)

        sql = f"UPDATE internal_stock_items SET {', '.join(fields_to_update)} WHERE item_id = ?"
        try:
            cursor = conn.execute(sql, tuple(values))
            if cursor.rowcount == 0:
                return {"success": False, "error": "Item not found or no changes made."}
            logger.info("Internal stock item updated: %s", item_id)
            return {"success": True}
        except Exception as exc:
            message = str(exc)
            if "UNIQUE" in message.upper() and "item_code" in message:
                return {
                    "success": False,
                    "error": f"Item code '{update_data.get('item_code')}' already exists for another item.",
                }
            logger.error("Error updating stock item %s: %s", item_id, exc, exc_info=True)
            return {"success": False, "error": f"Database error: {exc}"}

    @_manage_conn
    def delete_item(self, item_id: str, conn=None) -> Dict[str, Any]:
        """
        Deletes an item.

        The schema has no soft-delete column, so this is a real ``DELETE``.
        """
        try:
            cursor = conn.execute(
                "DELETE FROM internal_stock_items WHERE item_id = ?", (item_id,)
            )
            if cursor.rowcount == 0:
                return {"success": False, "error": "Item not found."}
            logger.info("Internal stock item deleted: %s", item_id)
            return {"success": True}
        except Exception as exc:
            logger.error("Error deleting stock item %s: %s", item_id, exc, exc_info=True)
            return {"success": False, "error": f"Database error: {exc}"}

    @_manage_conn
    def get_total_items_count(self, filters: Optional[Dict[str, Any]] = None, conn=None) -> int:
        """Counts the items matching ``filters`` (``COUNT(*)`` in SQL)."""
        sql = "SELECT COUNT(*) FROM internal_stock_items"
        where_clauses: List[str] = []
        params: List[Any] = []

        if filters:
            if filters.get("category"):
                where_clauses.append("category = ?")
                params.append(filters["category"])
            if filters.get("item_name"):
                where_clauses.append("item_name LIKE ?")
                params.append(f"%{filters['item_name']}%")
            if filters.get("item_code"):
                where_clauses.append("item_code = ?")
                params.append(filters["item_code"])

        if where_clauses:
            sql += " WHERE " + " AND ".join(where_clauses)

        try:
            cursor = conn.execute(sql, tuple(params))
            return cursor.fetchone()[0]
        except Exception as exc:
            logger.error("Error counting stock items: %s", exc, exc_info=True)
            return 0


# Instantiate the CRUD class for easy import and use
internal_stock_items_crud_instance = InternalStockItemsCRUD()

# Expose functions for direct import if preferred
add_item = internal_stock_items_crud_instance.add_item
get_item_by_id = internal_stock_items_crud_instance.get_item_by_id
get_item_by_code = internal_stock_items_crud_instance.get_item_by_code
get_items = internal_stock_items_crud_instance.get_items
update_item = internal_stock_items_crud_instance.update_item
delete_item = internal_stock_items_crud_instance.delete_item
get_total_items_count = internal_stock_items_crud_instance.get_total_items_count
