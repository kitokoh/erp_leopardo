import os
import sys
from pathlib import Path

# Set a dummy secret key for the tests to run before any other imports
os.environ['API_SECRET_KEY'] = 'test_secret_key_for_jules'
os.environ['ALGORITHM'] = 'HS256'
os.environ['ACCESS_TOKEN_EXPIRE_MINUTES'] = '30'

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session
from app.db.session_manager import Base
from app.core.config import CONFIG
from app.models.db.settings.status_setting import StatusSetting

# Use a separate test database
TEST_SQLALCHEMY_DATABASE_URL = CONFIG["database_url"] + "_test"
engine = create_engine(TEST_SQLALCHEMY_DATABASE_URL)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

from app.api.main import app
from app.db.session_manager import get_db as get_db_session

# Override the get_db_session dependency for testing
def override_get_db_session():
    try:
        db = TestingSessionLocal()
        yield db
    finally:
        db.close()

app.dependency_overrides[get_db_session] = override_get_db_session

from app.db.session_manager import session_manager

from app.db.cruds.users import users_crud

@pytest.fixture(scope="session")
def _session_db() -> Session:
    """
    A clean test database for the whole session.

    The previous version relied on ``Base.metadata.drop_all()`` to reset the
    schema. That call cannot order the tables because ``clients`` and
    ``templates`` reference each other, and SQLite cannot ALTER around the
    cycle, so the drop silently left the old tables (and their indexes) behind.
    The next ``create_all()`` then failed with
    ``index ix_acc_chart_of_accounts_name already exists`` — which is why the
    whole suite errored out on a second run.

    Deleting the database file is deterministic and does not depend on the
    metadata being sortable.
    """
    db_path = TEST_SQLALCHEMY_DATABASE_URL[len("sqlite:///"):]
    # The engine is created at import time, so it may already hold pooled
    # connections to the previous run's file. Deleting the file without
    # disposing first leaves those connections pointing at the old inode, and
    # create_all() then sees the stale schema ("index ... already exists").
    engine.dispose()
    if os.path.exists(db_path):
        os.remove(db_path)

    session_manager.initialize(TEST_SQLALCHEMY_DATABASE_URL)
    Base.metadata.create_all(bind=engine)
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()
        if os.path.exists(db_path):
            os.remove(db_path)

@pytest.fixture()
def db_session(_session_db: Session) -> Session:
    """
    The shared test database, exposed under the name the tests already use.

    Why this indirection
    --------------------
    ``setup_test_user`` below is session-scoped and autouse, so it must depend on
    a session-scoped fixture. It used to depend on ``db_session`` by name \u2014 and
    six test modules redefine ``db_session`` locally as a *function*-scoped
    fixture. Pytest resolves a fixture by name, so those modules made the
    session-scoped fixture request a function-scoped one and every test in them
    died at setup with ``ScopeMismatch`` (61 errors), before a single assertion
    ran.

    The session-scoped database now has a private name (``_session_db``) that no
    test module overrides, and ``db_session`` is a thin function-scoped view of
    it. A module that still defines its own ``db_session`` keeps working exactly
    as before; a module that does not gets the shared database.
    """
    return _session_db


from app.utils.auth import hash_password as util_hash_password

from app.db.cruds.users import roles_crud

@pytest.fixture(scope="session", autouse=True)
def setup_test_user(_session_db: Session):
    role = roles_crud.get_role_by_name(_session_db, "Administrator")
    if not role:
        role = roles_crud.add_role(_session_db, "Administrator", "Administrator role")

    user = users_crud.get_user_by_username(_session_db, CONFIG['default_admin_username'])
    if not user:
        hashed_password = util_hash_password(CONFIG['default_admin_password'])
        users_crud.add_user(
            db=_session_db,
            username=CONFIG['default_admin_username'],
            password=CONFIG['default_admin_password'],
            role_id=role.role_id,
            full_name="Test Admin",
            email="admin@test.com"
        )

def pytest_configure(config):
    """
    Allows plugins and conftest files to perform initial configuration.
    This hook is called for every plugin and initial conftest file
    after command line options have been parsed.
    """
    # Add project root to path to allow absolute imports
    project_root = os.path.abspath(os.path.join(os.path.dirname(__file__)))
    if project_root not in sys.path:
        sys.path.insert(0, project_root)

    # Set a dummy secret key for the tests to run
    os.environ['API_SECRET_KEY'] = 'test_secret_key_for_jules'
    os.environ['ALGORITHM'] = 'HS256'
    os.environ['ACCESS_TOKEN_EXPIRE_MINUTES'] = '30'
    # The 'app' directory should be automatically added to the path by pytest
    # because of the `packages` configuration in pyproject.toml and the fact
    # that we run pytest from the root.
    pass
