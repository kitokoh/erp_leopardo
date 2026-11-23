"""
Idempotent seeder for the production-management statuses.

Why this exists
---------------
The production flow (win a project -> capture everything -> manage it) needs
statuses to attach to orders (`status_type='Project'`) and to steps
(`status_type='Task'`). On a fresh database none of them exist, so:

  * `POST /api/production/orders` could not resolve a default 'Planning' status
    and created orders with a NULL status, which the GUI cannot display;
  * the status dropdowns of the production screens were empty.

This seeder is safe to run on every API start: it only inserts the statuses
that are missing and never touches existing rows.
"""

import logging

logger = logging.getLogger(__name__)

# (status_name, status_type, color_hex, sort_order)
PRODUCTION_STATUSES = [
    # Production orders (projects)
    ("Planning", "Project", "#3498db", 1),
    ("En production", "Project", "#e67e22", 2),
    ("Livre", "Project", "#27ae60", 3),
    # Production steps (tasks)
    ("A faire", "Task", "#95a5a6", 1),
    ("En cours", "Task", "#f39c12", 2),
    ("Termine", "Task", "#2ecc71", 3),
]


def seed_production_statuses(db=None) -> dict:
    """
    Ensures the production statuses exist.

    Args:
        db: optional SQLAlchemy Session. When omitted, the CRUD layer opens its
            own connection (the desktop GUI path).

    Returns:
        dict: {'created': [...], 'existing': [...], 'errors': [...]}
    """
    from app.db.cruds.misc import status_settings_crud

    created, existing, errors = [], [], []

    for name, status_type, color, order in PRODUCTION_STATUSES:
        try:
            found = status_settings_crud.get_status_setting_by_name(name, status_type, conn=db)
            if found:
                existing.append(f"{status_type}:{name}")
                continue

            result = status_settings_crud.add_status_setting(
                status_name=name, status_type=status_type,
                color_hex=color, sort_order=order, conn=db,
            )
            if result:
                created.append(f"{status_type}:{name}")
            else:
                errors.append(f"{status_type}:{name} (insert returned falsy)")
        except Exception as e:  # never let seeding break the API startup
            errors.append(f"{status_type}:{name} ({type(e).__name__}: {e})")
            logger.warning("Could not seed production status %s/%s: %s", status_type, name, e)

    if created:
        logger.info("Seeded production statuses: %s", ", ".join(created))
    if errors:
        logger.warning("Production status seeding errors: %s", "; ".join(errors))

    return {"created": created, "existing": existing, "errors": errors}


if __name__ == "__main__":  # pragma: no cover - manual run helper
    import os

    logging.basicConfig(level=logging.INFO)

    # The CRUD layer needs an initialised engine/session factory. The API does
    # this in its lifespan; a standalone run has to do it itself, otherwise
    # every insert fails with "Database session factory is not initialized".
    from app.core.config import CONFIG
    from app.db.session_manager import session_manager

    db_path = os.getenv("DATABASE_PATH") or CONFIG["database_path"]
    session_manager.initialize_engine_and_session(db_path)

    session = session_manager.get_session()
    try:
        print(seed_production_statuses(db=session))
    finally:
        session.close()
