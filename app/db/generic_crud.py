import sqlite3
import functools
import logging
from app.db.connection import get_raw_sqlite_connection

logger = logging.getLogger(__name__)

def _manage_conn(func):
    """
    Decorator for the cursor-based CRUD modules.

    Those modules are written against the DB-API (``conn.cursor()``,
    ``?`` placeholders, ``dict(row)``), so they need a raw ``sqlite3.Connection``
    — NOT a SQLAlchemy ``Session``. Passing a Session here used to raise
    ``AttributeError: 'Session' object has no attribute 'cursor'`` and broke
    every cursor-based CRUD (tasks, products, clients, ...).

    If the caller supplies ``conn=`` it is used as-is (allowing a caller to
    group several CRUD calls in one transaction); otherwise a connection is
    opened, committed and closed here.
    """
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        conn = kwargs.get('conn')
        if conn is not None:
            # Caller-managed connection: do not commit/close it here.
            return func(*args, **kwargs)

        conn = None
        try:
            conn = get_raw_sqlite_connection()
            kwargs['conn'] = conn
            result = func(*args, **kwargs)
            conn.commit()
            return result
        except sqlite3.Error as e:
            logger.error(f"Database error in function '{func.__name__}': {e}", exc_info=True)
            if conn:
                conn.rollback()
            return None
        finally:
            if conn is not None:
                conn.close()
    return wrapper

class GenericCRUD:
    def __init__(self, table_name, primary_key, db_path=None):
        self.table_name = table_name
        self.primary_key = primary_key
        self.db_path = db_path

    def create(self, data: dict, conn: sqlite3.Connection = None):
        if conn is None:
            with get_db_connection(self.db_path) as conn:
                return self._execute_create(conn, data)
        else:
            return self._execute_create(conn, data)

    def _execute_create(self, conn: sqlite3.Connection, data: dict):
        columns = ', '.join(data.keys())
        placeholders = ', '.join('?' for _ in data)
        sql = f"INSERT INTO {self.table_name} ({columns}) VALUES ({placeholders})"
        try:
            cursor = conn.cursor()
            cursor.execute(sql, tuple(data.values()))
            # No commit here if conn is passed in, assuming caller manages transaction
            return True
        except sqlite3.Error as e:
            logger.error(f"Error creating record in {self.table_name}: {e}")
            return False

    def read(self, pk_value, conn: sqlite3.Connection = None):
        if conn is None:
            with get_db_connection(self.db_path) as conn:
                return self._execute_read(conn, pk_value)
        else:
            return self._execute_read(conn, pk_value)

    def _execute_read(self, conn: sqlite3.Connection, pk_value):
        sql = f"SELECT * FROM {self.table_name} WHERE {self.primary_key} = ?"
        try:
            cursor = conn.cursor()
            cursor.execute(sql, (pk_value,))
            row = cursor.fetchone()
            return dict(row) if row else None
        except sqlite3.Error as e:
            logger.error(f"Error reading record from {self.table_name}: {e}")
            return None

    def update(self, pk_value, data: dict, conn: sqlite3.Connection = None):
        if conn is None:
            with get_db_connection(self.db_path) as conn:
                return self._execute_update(conn, pk_value, data)
        else:
            return self._execute_update(conn, pk_value, data)

    def _execute_update(self, conn: sqlite3.Connection, pk_value, data: dict):
        if not data:
            return False
        columns = ', '.join(f"{key} = ?" for key in data)
        sql = f"UPDATE {self.table_name} SET {columns} WHERE {self.primary_key} = ?"
        params = list(data.values())
        params.append(pk_value)
        try:
            cursor = conn.cursor()
            cursor.execute(sql, tuple(params))
            return cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error updating record in {self.table_name}: {e}")
            return False

    def delete(self, pk_value, conn: sqlite3.Connection = None):
        if conn is None:
            with get_db_connection(self.db_path) as conn:
                return self._execute_delete(conn, pk_value)
        else:
            return self._execute_delete(conn, pk_value)

    def _execute_delete(self, conn: sqlite3.Connection, pk_value):
        sql = f"DELETE FROM {self.table_name} WHERE {self.primary_key} = ?"
        try:
            cursor = conn.cursor()
            cursor.execute(sql, (pk_value,))
            return cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error deleting record from {self.table_name}: {e}")
            return False
