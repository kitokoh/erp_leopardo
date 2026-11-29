import sqlite3
import logging
from typing import Dict, Any, Optional, List
from datetime import datetime
from ...generic_crud import _manage_conn

logger = logging.getLogger(__name__)

@_manage_conn
def add_product(product_data: dict, conn: sqlite3.Connection = None) -> Dict[str, Any]:
    """
    Adds a new product to the database.

    Returns ``{'success': True, 'id': <new id>}`` or
    ``{'success': False, 'error': '<reason>'}``.

    The return type is a dict because that is what every caller expects:
    ``api/products.py``, ``commande_dialog`` and
    ``manage_global_products_dialog`` all do ``result.get('success')``. The
    function used to return a bare ``int``, so those three call sites raised
    ``AttributeError: 'int' object has no attribute 'get'`` — creating a product
    from the GUI or the API failed after the row had already been inserted.

    ``product_code`` is written when supplied: the column exists since migration
    ``c6f1a8d3e5b2`` and the API declares it required.
    """
    cursor = conn.cursor()
    now = datetime.utcnow().isoformat()

    columns = (
        'product_name', 'description', 'category', 'base_unit_price',
        'is_active', 'created_at', 'updated_at', 'language_code', 'weight',
        'dimensions', 'unit_of_measure', 'product_code',
    )
    unknown = set(product_data) - set(columns)
    if unknown:
        logger.warning(
            "add_product: ignoring keys that are not columns of `products`: %s",
            sorted(unknown),
        )

    sql = f"""
        INSERT INTO products ({', '.join(columns)})
        VALUES ({', '.join('?' for _ in columns)})
    """
    params = (
        product_data.get('product_name'),
        product_data.get('description'),
        product_data.get('category'),
        product_data.get('base_unit_price'),
        product_data.get('is_active', True),
        now,
        now,
        product_data.get('language_code') or 'fr',
        product_data.get('weight'),
        product_data.get('dimensions'),
        product_data.get('unit_of_measure'),
        product_data.get('product_code'),
    )
    try:
        cursor.execute(sql, params)
        return {'success': True, 'id': cursor.lastrowid}
    except sqlite3.IntegrityError as e:
        logger.error(f"Error adding product (integrity): {e}")
        return {'success': False, 'error': f"Constraint violated: {e}"}
    except sqlite3.Error as e:
        logger.error(f"Error adding product: {e}")
        return {'success': False, 'error': str(e)}

@_manage_conn
def get_product_by_id(product_id: int, conn: sqlite3.Connection = None, include_deleted: bool = False) -> Optional[Dict[str, Any]]:
    """Fetches a single product by its ID."""
    query = "SELECT * FROM products WHERE product_id = ?"
    if not include_deleted:
        query += " AND is_deleted = 0"

    cursor = conn.cursor()
    cursor.execute(query, (product_id,))
    row = cursor.fetchone()
    return dict(row) if row else None


@_manage_conn
def get_product_by_code(
    product_code: str, conn: sqlite3.Connection = None, include_deleted: bool = False
) -> Optional[Dict[str, Any]]:
    """
    Fetches a single product by its ``product_code``.

    ``app/api/products.py`` has always exposed ``GET /api/products/code/{code}``
    and called this function, but it did not exist — the route raised
    ``AttributeError`` and answered 500. The column it queries was added in
    migration ``c6f1a8d3e5b2``.
    """
    query = "SELECT * FROM products WHERE product_code = ?"
    if not include_deleted:
        query += " AND is_deleted = 0"

    cursor = conn.cursor()
    cursor.execute(query, (product_code,))
    row = cursor.fetchone()
    return dict(row) if row else None

@_manage_conn
def get_product_by_name(product_name: str, conn: sqlite3.Connection = None, include_deleted: bool = False) -> Optional[Dict[str, Any]]:
    """Fetches a single product by its name."""
    query = "SELECT * FROM products WHERE product_name = ?"
    if not include_deleted:
        query += " AND is_deleted = 0"

    cursor = conn.cursor()
    cursor.execute(query, (product_name,))
    row = cursor.fetchone()
    return dict(row) if row else None

def _build_product_where(include_deleted: bool = False, filters: dict = None) -> tuple[str, list]:
    """
    Builds the ``WHERE`` clause shared by the listing and the count.

    ``category`` and ``language_code`` are part of the public filter contract of
    ``GET /api/products`` but were silently ignored: the API accepted them and
    returned every product. They are applied here, and the same builder feeds
    the count so ``total`` can never disagree with the page.
    """
    conditions = []
    params = []

    if not include_deleted:
        conditions.append("is_deleted = 0")

    if filters:
        if 'is_active' in filters:
            conditions.append("is_active = ?")
            params.append(1 if filters['is_active'] else 0)
        if filters.get('category'):
            conditions.append("category = ?")
            params.append(filters['category'])
        if filters.get('language_code'):
            conditions.append("language_code = ?")
            params.append(filters['language_code'])
        if filters.get('search'):
            conditions.append("product_name LIKE ?")
            params.append(f"%{filters['search']}%")

    where = (" WHERE " + " AND ".join(conditions)) if conditions else ""
    return where, params


@_manage_conn
def get_all_products(conn: sqlite3.Connection = None, skip: int = 0, limit: int = 100, include_deleted: bool = False, filters: dict = None) -> List[Dict[str, Any]]:
    """Retrieves all products with pagination and optional filters."""
    query = "SELECT * FROM products"
    where, params = _build_product_where(include_deleted=include_deleted, filters=filters)
    query += where + " ORDER BY product_name LIMIT ? OFFSET ?"
    params.extend([limit, skip])

    cursor = conn.cursor()
    cursor.execute(query, tuple(params))
    return [dict(row) for row in cursor.fetchall()]


@_manage_conn
def count_products(conn: sqlite3.Connection = None, include_deleted: bool = False, filters: dict = None) -> int:
    """Number of products matching ``filters``, before pagination."""
    query = "SELECT COUNT(*) FROM products"
    where, params = _build_product_where(include_deleted=include_deleted, filters=filters)
    query += where

    cursor = conn.cursor()
    cursor.execute(query, tuple(params))
    row = cursor.fetchone()
    return int(row[0]) if row else 0

@_manage_conn
def get_products_by_name_pattern(name_pattern: str, conn: sqlite3.Connection = None, include_deleted: bool = False) -> List[Dict[str, Any]]:
    """Fetches products with names matching a pattern."""
    query = "SELECT * FROM products WHERE product_name LIKE ?"
    if not include_deleted:
        query += " AND is_deleted = 0"

    cursor = conn.cursor()
    cursor.execute(query, (f"%{name_pattern}%",))
    return [dict(row) for row in cursor.fetchall()]

@_manage_conn
def update_product(product_id: int, update_data: Dict[str, Any], conn: sqlite3.Connection = None) -> bool:
    """Updates a product's information."""
    if not update_data:
        return False

    update_data['updated_at'] = datetime.utcnow().isoformat()

    valid_columns = ['product_name', 'description', 'category', 'base_unit_price', 'is_active', 'updated_at', 'language_code', 'weight', 'dimensions', 'unit_of_measure', 'is_deleted', 'deleted_at', 'product_code']
    to_set = {k: v for k, v in update_data.items() if k in valid_columns}
    if not to_set: return False

    set_clauses = [f"{k} = ?" for k in to_set.keys()]
    params_list = list(to_set.values())
    params_list.append(product_id)
    sql = f"UPDATE products SET {', '.join(set_clauses)} WHERE product_id = ?"

    try:
        cursor = conn.cursor()
        cursor.execute(sql, tuple(params_list))
        return cursor.rowcount > 0
    except sqlite3.Error as e:
        logger.error(f"Error updating product {product_id}: {e}")
        return False

@_manage_conn
def delete_product(product_id: int, conn: sqlite3.Connection = None) -> bool:
    """Soft deletes a product."""
    update_data = {
        'is_deleted': True,
        'is_active': False,
        'deleted_at': datetime.utcnow().isoformat()
    }
    return update_product(product_id, update_data, conn=conn)

# Note: The following functions are not implemented as they depend on other tables that might also need refactoring.
# This is a placeholder for the functions that were in the original file.
def add_product_dimension(product_id: int, dimension_data: dict, conn: sqlite3.Connection = None):
    logger.warning("add_product_dimension is not implemented")
    return None

def get_product_dimension(product_id: int, conn: sqlite3.Connection = None):
    logger.warning("get_product_dimension is not implemented")
    return None

def add_product_equivalence(product_id_a: int, product_id_b: int, conn: sqlite3.Connection = None):
    logger.warning("add_product_equivalence is not implemented")
    return None

def get_equivalent_products(product_id: int, conn: sqlite3.Connection = None):
    logger.warning("get_equivalent_products is not implemented")
    return []

def get_total_products_count(conn: sqlite3.Connection = None, include_deleted: bool = False) -> int:
    """
    Counts the products.

    Was a stub returning 0, which made every "total products" figure in the UI
    read as zero. The count is now really executed.
    """
    query = "SELECT COUNT(*) AS n FROM products"
    if not include_deleted:
        query += " WHERE is_deleted = 0"
    try:
        cursor = conn.cursor()
        cursor.execute(query)
        row = cursor.fetchone()
        return int(row['n']) if row else 0
    except sqlite3.Error as e:
        logger.error(f"Error counting products: {e}")
        return 0

# This is a class instance that is not used anymore, but kept for compatibility with other files that might import it.
class ProductsCRUD:
    pass

products_crud_instance = ProductsCRUD()
