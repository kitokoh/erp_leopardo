import os
import logging
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session

# --- Declarative base -------------------------------------------------------
# This is the single source of truth for the SQLAlchemy declarative base used
# by every ORM model in the application (app/models/db/**). It is imported by
# ~114 modules as `from app.db.session_manager import Base`. It must live here
# so that all models share one metadata registry (required by Alembic and by
# Base.metadata.create_all()).
try:  # SQLAlchemy >= 1.4
    from sqlalchemy.orm import declarative_base
except ImportError:  # pragma: no cover - legacy SQLAlchemy
    from sqlalchemy.ext.declarative import declarative_base

Base = declarative_base()


class DatabaseSessionManager:
    _instance = None

    def __new__(cls, *args, **kwargs):
        if not cls._instance:
            cls._instance = super(DatabaseSessionManager, cls).__new__(cls)
        return cls._instance

    def __init__(self):
        if hasattr(self, '_initialized') and self._initialized:
            return

        self.engine = None
        self.SessionLocal = None
        self._initialized = True

    def initialize_engine_and_session(self, db_path: str):
        """
        Initialises the SQLAlchemy engine/session factory.

        The application historically had TWO independent engines: this one and
        the one in app.db.connection (used by ~57 CRUD modules through
        get_db_connection()). Only one of them was ever initialised depending on
        the entry point, so the other family of CRUDs failed at runtime with
        "Database session factory is not initialized".

        This method now delegates to app.db.connection.initialize_engine_and_session
        and mirrors its engine/SessionLocal, so a single call initialises BOTH
        and every CRUD family shares one engine.
        """
        if self.engine is None:
            try:
                import app.db.connection as _connection
                _connection.initialize_engine_and_session(
                    {"database_type": "sqlite", "database_path": db_path}
                )
                # Mirror the shared engine/session factory.
                self.engine = _connection.engine
                self.SessionLocal = _connection.SessionLocal

                # Import every ORM model so that SQLAlchemy can resolve all
                # relationship() targets. Without this, the first query raised
                # "expression 'Permission' failed to locate a name" because
                # only a subset of models had been imported by the caller.
                try:
                    import app.db.import_all_models  # noqa: F401
                except Exception as e_models:  # pragma: no cover
                    logging.warning(f"Could not import all ORM models: {e_models}")

                logging.info(f"Database engine and session initialized for path: {db_path}")
            except Exception as e:
                logging.critical(f"Failed to initialize database engine: {e}", exc_info=True)
                raise

    def get_session(self) -> Session:
        if self.SessionLocal is None:
            logging.error("SessionLocal not initialized. Call initialize_engine_and_session first.")
            raise RuntimeError("Database session factory is not initialized.")
        return self.SessionLocal()

    def initialize(self, database_url: str):
        """
        Backwards-compatible alias used by the test suite (conftest.py) and by
        app/db/db_seed.py, which call `session_manager.initialize(<url>)`.
        That method never existed, so every test errored at fixture setup with
        "AttributeError: 'DatabaseSessionManager' object has no attribute
        'initialize'". Accepts either a SQLAlchemy URL ("sqlite:///path") or a
        plain filesystem path.
        """
        if database_url.startswith("sqlite:///"):
            db_path = database_url[len("sqlite:///"):]
        elif database_url.startswith("sqlite://"):
            db_path = database_url[len("sqlite://"):]
        else:
            db_path = database_url
        return self.initialize_engine_and_session(db_path)

    def get_engine(self):
        if self.engine is None:
            logging.error("Engine not initialized. Call initialize_engine_and_session first.")
            raise RuntimeError("Database engine is not initialized.")
        return self.engine

# Singleton instance
session_manager = DatabaseSessionManager()


def get_db():
    """
    FastAPI dependency that yields a SQLAlchemy session and always closes it.

    Imported by the API routers as `from app.db.session_manager import get_db`.
    The engine/session factory must have been initialised beforehand via
    `session_manager.initialize_engine_and_session(...)` (done at startup by
    app.core.initializer.initialize_database or by the API bootstrap).
    """
    db = session_manager.get_session()
    try:
        yield db
    finally:
        db.close()
