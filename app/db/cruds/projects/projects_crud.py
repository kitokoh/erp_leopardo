import sqlite3
import uuid
from datetime import date, datetime, timezone
import logging
from sqlalchemy import text
from sqlalchemy.orm import Session
from app.models.db.projects.project import Project
from app.models.db.settings.status_setting import StatusSetting
from ..generic_crud import _manage_conn

from app.models.db.clients.client import Client

logger = logging.getLogger(__name__)


def _project_columns() -> set[str]:
    """Names of the real columns of the `projects` table."""
    return {column.name for column in Project.__table__.columns}


def _filter_project_data(project_data: dict) -> dict:
    """
    Drops keys that are not columns of `projects`.

    The production dialogs (app/project_management/dialogs/*) send
    ``'project_type': 'PRODUCTION'`` to mark an order as a production order.
    That key has never existed in the schema, so ``Project(**project_data)``
    raised ``TypeError: 'project_type' is an invalid keyword argument for
    Project`` and creating a production order from the GUI failed outright.
    Filtering here keeps the GUI working without inventing a column: the
    production/project distinction is carried by the status and by the fact
    that the row has production steps.
    """
    columns = _project_columns()
    unknown = set(project_data) - columns
    if unknown:
        logger.debug(
            "projects_crud: ignoring non-column keys %s for the projects table.",
            sorted(unknown),
        )
    filtered = {k: v for k, v in project_data.items() if k in columns}

    # ``start_date`` / ``deadline_date`` are SQLAlchemy ``Date`` columns, which
    # reject strings ("SQLite Date type only accepts Python date objects as
    # input"). The PyQt5 dialogs and the API both send ISO strings, so every
    # creation from those paths failed with a StatementError that add_project
    # swallowed into a bare ``None``. Coerce here, once, for every caller.
    for key in ("start_date", "deadline_date"):
        value = filtered.get(key)
        if isinstance(value, str) and value:
            try:
                filtered[key] = date.fromisoformat(value[:10])
            except ValueError:
                logger.warning("projects_crud: dropping unparsable %s=%r", key, value)
                filtered.pop(key, None)

    return filtered


def add_project(db: Session, project_data: dict) -> str | None:
    """
    Adds a new project to the Projects table.
    Expected project_data keys: client_id, project_name, description,
    start_date, deadline_date, budget, status_id.
    Optional keys: manager_team_member_id, priority.
    """
    logging.info(f"projects_crud.add_project: Attempting to add project with data: {project_data}")
    new_project_id = str(uuid.uuid4())

    new_project = Project(
        project_id=new_project_id,
        **_filter_project_data(project_data)
    )
    db.add(new_project)
    try:
        db.commit()
        logger.info(f"Project '{project_data['project_name']}' added with ID: {new_project_id} for client {project_data.get('client_id')}.")
        return new_project_id
    except Exception as e:
        logger.error(f"projects_crud.add_project: Failed to add project with data {project_data}. Error: {type(e).__name__} - {e}", exc_info=True)
        db.rollback()
        return None

def get_project_by_id(db: Session, project_id: str) -> dict | None:
    """Retrieves a project by its ID."""
    project = db.query(Project).filter(Project.project_id == project_id).first()
    return project.__dict__ if project else None

def get_projects_by_client_id(db: Session, client_id: str) -> list[dict]:
    """Retrieves all projects for a given client_id, ordered by creation date."""
    return [p.__dict__ for p in db.query(Project).filter(Project.client_id == client_id).order_by(Project.created_at.desc()).all()]

def get_project_by_client_id(db: Session, client_id: str) -> dict | None:
    """Retrieves the first project for a given client_id."""
    project = db.query(Project).filter(Project.client_id == client_id).first()
    return project.__dict__ if project else None

def update_project(db: Session, project_id: str, project_data: dict) -> bool:
    """
    Updates an existing project.
    Valid fields in project_data: project_name, description, start_date,
    deadline_date, budget, status_id, manager_team_member_id, priority, progress_percentage.
    """
    project = db.query(Project).filter(Project.project_id == project_id).first()
    if not project:
        return False

    # Same guard as add_project: the production dialogs send 'project_type',
    # which is not a column. setattr() would silently attach it to the instance
    # instead of failing, so the value would look accepted and never persist.
    for key, value in _filter_project_data(project_data).items():
        setattr(project, key, value)

    try:
        db.commit()
        logger.info(f"Project {project_id} updated successfully.")
        return True
    except Exception as e:
        logger.error(f"Database error updating project {project_id}: {e}", exc_info=True)
        db.rollback()
        return False

from app.models.db.misc.tasks import Task
from app.models.db.misc.task_dependency import TaskDependency
from app.models.db.projects.milestone import Milestone

def delete_project_and_tasks(db: Session, project_id: str) -> bool:
    """
    Deletes a project, its tasks, their dependency edges and its milestones.

    The `task_dependencies` and `milestones` foreign keys declare
    ``ON DELETE CASCADE``, but SQLite only enforces that when
    ``PRAGMA foreign_keys = ON`` is set on the connection, and the SQLAlchemy
    engine used here does not set it. Relying on the cascade therefore left
    orphan edges behind: deleting an order and creating a new one reused the
    same task ids, and the new steps inherited the old order's dependencies
    (a fresh step came back already blocked, and adding the same edge answered
    "already exists"). The children are deleted explicitly, in dependency order.
    """
    project = db.query(Project).filter(Project.project_id == project_id).first()
    if not project:
        return False

    try:
        task_ids = [
            row[0] for row in
            db.query(Task.task_id).filter(Task.project_id == project_id).all()
        ]

        if task_ids:
            # Edges first: they reference the tasks that are about to go.
            db.query(TaskDependency).filter(
                (TaskDependency.task_id.in_(task_ids))
                | (TaskDependency.depends_on_task_id.in_(task_ids))
            ).delete(synchronize_session=False)

        db.query(Milestone).filter(Milestone.project_id == project_id).delete(
            synchronize_session=False
        )
        db.query(Task).filter(Task.project_id == project_id).delete(
            synchronize_session=False
        )

        # Then delete the project
        db.delete(project)

        db.commit()
        logger.info(f"Project {project_id} and its tasks deleted successfully.")
        return True
    except Exception as e:
        logger.error(f"Database error deleting project {project_id} and its tasks: {e}", exc_info=True)
        db.rollback()
        return False

def delete_project(db: Session, project_id: str) -> bool:
    """
    Deletes a project by its ID (hard delete), with its steps.

    ``tasks.project_id`` is a real foreign key, so deleting a project that still
    has steps raised ``FOREIGN KEY constraint failed`` and the function returned
    ``False`` — deleting a production order from the GUI silently did nothing.
    The steps are removed first, in the same transaction.
    """
    project = db.query(Project).filter(Project.project_id == project_id).first()
    if not project:
        return False

    try:
        # Dependencies first: they reference the steps.
        db.execute(
            text(
                "DELETE FROM task_dependencies WHERE task_id IN "
                "(SELECT task_id FROM tasks WHERE project_id = :pid) "
                "OR depends_on_task_id IN "
                "(SELECT task_id FROM tasks WHERE project_id = :pid)"
            ),
            {"pid": project_id},
        )
        db.query(Task).filter(Task.project_id == project_id).delete(
            synchronize_session=False
        )
        db.delete(project)
        db.commit()
        logger.info(f"Project {project_id} and its steps deleted successfully.")
        return True
    except Exception as e:
        logger.error(f"Database error deleting project {project_id}: {e}", exc_info=True)
        db.rollback()
        return False

def get_all_projects(db: Session, skip: int = 0, limit: int = 100) -> list[dict]:
    """Retrieves all projects with pagination."""
    return [p.__dict__ for p in db.query(Project).order_by(Project.created_at.desc()).offset(skip).limit(limit).all()]

def list_projects_paginated(
    db: Session,
    *,
    skip: int = 0,
    limit: int = 100,
    client_id: str | None = None,
    status_id: int | None = None,
    search: str | None = None,
) -> tuple[list[dict], int]:
    """
    Lists projects with the filters and the pagination applied **in SQL**.

    Returns ``(rows, total)`` where ``total`` is the number of rows matching the
    filters *before* pagination, so a caller can build a real page object
    (``total``, ``page_count``) instead of guessing from the page size.

    Why this exists: the production listing used to load every project
    (``get_all_projects(db, skip=0, limit=10_000)``) and then filter and slice
    the list in Python. That is correct but does not scale — the whole table
    crossed the wire on every request, and ``total`` was unknowable. The filters
    are the same ones, expressed as a WHERE clause, and the count is a separate
    ``COUNT(*)`` over the same predicate.
    """
    query = db.query(Project)

    if client_id:
        query = query.filter(Project.client_id == client_id)
    if status_id is not None:
        query = query.filter(Project.status_id == status_id)
    if search:
        # ilike() renders as lower(x) LIKE lower(y) on SQLite, so the match is
        # case-insensitive on every supported backend.
        query = query.filter(Project.project_name.ilike(f"%{search}%"))

    total = query.count()
    rows = (
        query.order_by(Project.created_at.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )
    return [p.__dict__ for p in rows], total

def get_total_projects_count(db: Session) -> int:
    """Returns the total number of projects."""
    try:
        return db.query(Project).count()
    except Exception as e:
        logger.error(f"Database error in get_total_projects_count: {e}", exc_info=True)
        return 0

def get_active_projects_count(db: Session) -> int:
    """
    Returns the count of active projects.
    'Active' is defined by not having a status that is marked as 'is_completion_status = TRUE'
    or 'is_archival_status = TRUE' in StatusSettings table.
    This requires a JOIN with StatusSettings.
    """
    try:
        count = (
            db.query(Project)
            .join(StatusSetting, Project.status_id == StatusSetting.status_id, isouter=True)
            .filter(
                (StatusSetting.is_completion_status == False) | (StatusSetting.is_completion_status == None),
                (StatusSetting.is_archival_status == False) | (StatusSetting.is_archival_status == None),
            )
            .count()
        )
        return count
    except Exception as e:
        logger.error(f"Database error in get_active_projects_count: {e}", exc_info=True)
        return 0

def get_active_project_count_by_country_id(db: Session, country_id: int) -> int:
    """
    Counts active projects for clients in a specific country.
    'Active' means project status is not marked as completion or archival.
    """
    try:
        count = (
            db.query(Project)
            .join(Client, Project.client_id == Client.client_id)
            .join(StatusSetting, Project.status_id == StatusSetting.status_id, isouter=True)
            .filter(Client.country_id == country_id)
            .filter(Client.is_deleted == False)
            .filter(Project.is_deleted == False)
            .filter(
                (StatusSetting.is_completion_status == False) | (StatusSetting.is_completion_status == None),
                (StatusSetting.is_archival_status == False) | (StatusSetting.is_archival_status == None),
                (StatusSetting.status_type == 'Project') | (StatusSetting.status_type == None)
            )
            .count()
        )
        return count
    except Exception as e:
        logger.error(f"DB error in get_active_project_count_by_country_id for country_id {country_id}: {e}", exc_info=True)
        return 0

__all__ = [
    "add_project",
    "get_project_by_id",
    "get_projects_by_client_id",
    "get_project_by_client_id",
    "update_project",
    "delete_project",
    "delete_project_and_tasks",
    "get_all_projects",
    "list_projects_paginated",
    "get_total_projects_count",
    "get_active_projects_count",
    "get_active_project_count_by_country_id", # Added new function
    # Added placeholders
    "search_projects",
    "get_projects_by_status",
    "get_projects_by_user",
    "get_overdue_tasks_count",
]

def get_overdue_tasks_count(db: Session) -> int:
    """
    Counts the number of overdue tasks.
    A task is considered overdue if its due_date has passed and it is not completed.
    """
    from app.models.db.misc.tasks import Task
    current_date = datetime.now(timezone.utc)
    try:
        count = (
            db.query(Task)
            .filter(Task.due_date < current_date, (Task.completed_at == None) | (Task.completed_at == ''))
            .count()
        )
        return count
    except Exception as e:
        logger.error(f"Database error in get_overdue_tasks_count: {e}", exc_info=True)
        return 0

# Placeholder functions
def search_projects(db: Session, search_term: str) -> list[dict]:
    logger.warning("Placeholder function `search_projects` called. Not yet implemented.")
    return []

def get_projects_by_status(db: Session, status_id: int) -> list[dict]:
    logger.warning("Placeholder function `get_projects_by_status` called. Not yet implemented.")
    return []

def get_projects_by_user(db: Session, user_id: str) -> list[dict]:
    logger.warning("Placeholder function `get_projects_by_user` called. Not yet implemented.")
    return []
