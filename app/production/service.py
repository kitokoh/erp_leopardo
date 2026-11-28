"""
Business rules for the production module.

This module is the single place where the production flow is expressed:

    win a project -> capture everything needed -> manage it from the platform

It is HTTP-agnostic: it takes a SQLAlchemy ``Session`` and plain dicts/models,
and raises the domain exceptions from ``app.production.errors``. The router in
``app/api/production/`` only translates.

Design notes
------------
* Orders are rows of ``projects``; steps are rows of ``tasks``. The desktop GUI
  uses the same tables, so both surfaces stay consistent.
* ``projects_crud`` is SQLAlchemy-based, while ``tasks_crud`` is written against
  the sqlite3 DB-API (``conn.cursor()``). The two families therefore must not
  share a connection object: passing a ``Session`` to a ``tasks_crud`` function
  raises ``AttributeError: 'Session' object has no attribute 'cursor'``. Every
  call below respects that split, which is also what the pre-existing API did.
* Progress is *derived* from the steps whenever a step changes, so the order
  header can never drift away from its steps. An explicit
  ``progress_percentage`` sent by a caller still wins (the GUI sets it directly).
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from typing import Any, Iterable, Optional

from sqlalchemy.orm import Session

from app.db.cruds.projects import projects_crud, tasks_crud
from app.db.cruds.misc import status_settings_crud
from app.db.cruds.misc import activity_logs_crud

from .errors import (
    Conflict,
    KpiNotFound,
    MilestoneNotFound,
    OrderNotFound,
    StepNotFound,
    ValidationFailed,
)
from .schemas import (
    MilestoneCreate,
    MilestoneUpdate,
    ProductionOrderCreate,
    ProductionOrderUpdate,
    ProductionStepCreate,
    ProductionStepUpdate,
    ProjectKpiCreate,
    ProjectKpiUpdate,
)

logger = logging.getLogger(__name__)

# Status names used as defaults. Kept in one place so the seeder, the service
# and the tests cannot drift apart.
ORDER_DEFAULT_STATUS = "Planning"
STEP_DEFAULT_STATUS = "A faire"
STEP_DONE_STATUS = "Termine"

# Status names that mean "this step is finished", used to derive progress when
# the status table has no is_completion_status flag set.
_STEP_DONE_NAMES = ("Termine", "Terminé", "Terminee", "Terminée", "Done", "Completed")


# --------------------------------------------------------------------------- #
# Serialisation helpers
# --------------------------------------------------------------------------- #
def serialize_order(project: Optional[dict]) -> Optional[dict]:
    """Drops SQLAlchemy internal state (``_sa_instance_state``) from a row."""
    if project is None:
        return None
    return {k: v for k, v in project.items() if not k.startswith("_")}


def _iso(value: Any) -> Any:
    """
    Converts ``date``/``datetime`` to an ISO string.

    The ``tasks`` CRUD layer talks to sqlite3 directly, and sqlite3's implicit
    date adapters are deprecated (removed in Python 3.12). Converting here keeps
    the raw layer on plain strings, which is what the schema stores anyway.
    """
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def _task_payload(data: dict) -> dict:
    """Normalises a step payload for the raw sqlite3 CRUD layer."""
    payload = dict(data)
    for key in ("due_date", "completed_at"):
        if key in payload:
            payload[key] = _iso(payload[key])
    return payload


# --------------------------------------------------------------------------- #
# Reference data
# --------------------------------------------------------------------------- #
def list_statuses(db: Session, status_type: str = "Project") -> list[dict]:
    """Statuses usable for production orders ('Project') or steps ('Task')."""
    if status_type not in ("Project", "Task"):
        raise ValidationFailed(
            f"Unknown status_type '{status_type}'. Expected 'Project' or 'Task'.",
            code="invalid_status_type",
        )
    return status_settings_crud.get_all_status_settings(type_filter=status_type, conn=db) or []


def resolve_status_id(db: Session, status_name: str, status_type: str) -> Optional[int]:
    """Maps a status NAME to its id, or None when it does not exist."""
    found = status_settings_crud.get_status_setting_by_name(status_name, status_type, conn=db)
    return found["status_id"] if found else None


def _require_status_id(db: Session, status_name: str, status_type: str) -> int:
    status_id = resolve_status_id(db, status_name, status_type)
    if status_id is None:
        raise ValidationFailed(
            f"Unknown {status_type.lower()} status '{status_name}'.",
            code="unknown_status",
            context={"status_name": status_name, "status_type": status_type},
        )
    return status_id


def default_order_status_id(db: Session) -> Optional[int]:
    return resolve_status_id(db, ORDER_DEFAULT_STATUS, "Project")


def default_step_status_id(db: Session) -> Optional[int]:
    for name in (STEP_DEFAULT_STATUS, "À faire", ORDER_DEFAULT_STATUS):
        found = resolve_status_id(db, name, "Task")
        if found is not None:
            return found
    return None


def _completion_status_ids(db: Session) -> set[int]:
    """
    Ids of the step statuses that mean "finished".

    Prefers the ``is_completion_status`` flag of ``status_settings`` and falls
    back to the well-known names, so progress still works on a database whose
    statuses were seeded without the flag.
    """
    ids: set[int] = set()
    for row in list_statuses(db, "Task"):
        if row.get("is_completion_status"):
            ids.add(row["status_id"])
        elif (row.get("status_name") or "").strip() in _STEP_DONE_NAMES:
            ids.add(row["status_id"])
    return ids


# --------------------------------------------------------------------------- #
# Orders
# --------------------------------------------------------------------------- #
def require_order(db: Session, project_id: str) -> dict:
    """Returns the order row or raises ``OrderNotFound``."""
    project = projects_crud.get_project_by_id(db, project_id)
    if not project:
        raise OrderNotFound(f"Production order '{project_id}' not found",
                            context={"project_id": project_id})
    return project


def _validate_order_dates(start: Optional[date], deadline: Optional[date]) -> None:
    if start and deadline and deadline < start:
        raise ValidationFailed(
            "deadline_date cannot be earlier than start_date.",
            code="invalid_date_range",
            context={"start_date": str(start), "deadline_date": str(deadline)},
        )


def _validate_client(db: Session, client_id: Optional[str]) -> None:
    """A production order must belong to a real, non-deleted client."""
    if not client_id:
        return
    from app.db.cruds.clients import clients_crud

    client = clients_crud.ClientsCRUD().get_client_by_id(db, client_id)
    if client is None:
        raise ValidationFailed(
            f"Client '{client_id}' not found.",
            code="unknown_client",
            context={"client_id": client_id},
        )


def _validate_manager(db: Session, manager_id: Optional[str]) -> None:
    if not manager_id:
        return
    from app.db.cruds.users import team_members_crud

    if team_members_crud.get_team_member_by_id(int(manager_id)) is None:
        raise ValidationFailed(
            f"Team member '{manager_id}' not found.",
            code="unknown_manager",
            context={"manager_team_member_id": manager_id},
        )


def create_order(db: Session, payload: ProductionOrderCreate) -> dict:
    """
    Step 1 + 2 of the flow: the company won a project and captures everything
    needed to run it, including the ordered production steps.

    Validation performed here (and not in the schema, because it needs the DB):
      * the client exists,
      * the manager exists,
      * the status exists (or a default is applied),
      * the date range is coherent,
      * step names are unique inside the order.
    """
    _validate_client(db, payload.client_id)
    _validate_manager(db, payload.manager_team_member_id)
    _validate_order_dates(payload.start_date, payload.deadline_date)

    order_data = payload.model_dump(
        exclude={"steps", "status"}, exclude_none=True
    )

    # Resolve the status: explicit id > explicit name > default 'Planning'.
    if not order_data.get("status_id"):
        if payload.status:
            order_data["status_id"] = _require_status_id(db, payload.status, "Project")
        else:
            default_id = default_order_status_id(db)
            if default_id is not None:
                order_data["status_id"] = default_id

    steps = payload.steps or []
    seen: set[str] = set()
    for step in steps:
        key = step.task_name.casefold()
        if key in seen:
            raise ValidationFailed(
                f"Duplicate production step '{step.task_name}' in the same order.",
                code="duplicate_step",
                context={"task_name": step.task_name},
            )
        seen.add(key)

    project_id = projects_crud.add_project(db, order_data)
    if not project_id:
        raise ValidationFailed("Could not create the production order.",
                               code="order_creation_failed")

    created_steps: list[dict] = []
    for step in steps:
        created_steps.append(add_step(db, project_id, step,
                                      _skip_order_check=True,
                                      _defer_dependencies=True))

    # Link the steps declared with depends_on_task_ids, now that ids exist.
    if any(step.depends_on_task_ids for step in steps):
        _link_declared_dependencies(db, project_id, steps, created_steps)

    recompute_progress(db, project_id)
    log_event(db, project_id, "order_created",
              f"Production order '{payload.project_name}' created with "
              f"{len(created_steps)} step(s).")

    return {
        "project_id": project_id,
        "project_name": payload.project_name,
        # Echoed back so the caller can confirm which customer the order was
        # opened for without a second round trip.
        "client_id": order_data.get("client_id"),
        "status_id": order_data.get("status_id"),
        "steps": created_steps,
    }


def _link_declared_dependencies(db: Session, project_id: str,
                                declared: list[ProductionStepCreate],
                                created: list[dict]) -> None:
    """
    Resolves ``depends_on_task_ids`` given at creation time.

    At creation the caller cannot know the ids yet, so it may reference steps by
    their position in the ``steps`` list (0-based). Both forms are accepted:
    an int that matches an already-created id, or an index into ``steps``.
    """
    id_by_index = {i: row["task_id"] for i, row in enumerate(created)}
    for index, step in enumerate(declared):
        if not step.depends_on_task_ids:
            continue
        task_id = id_by_index.get(index)
        if task_id is None:
            continue
        for ref in step.depends_on_task_ids:
            predecessor = id_by_index.get(ref, ref)
            if predecessor == task_id:
                continue
            try:
                add_dependency(db, project_id, task_id, predecessor)
            except (Conflict, StepNotFound) as exc:
                logger.warning("Could not link declared dependency %s -> %s: %s",
                               task_id, predecessor, exc.detail)


def list_orders(db: Session, *, skip: int = 0, limit: int = 100,
                client_id: Optional[str] = None,
                status_id: Optional[int] = None,
                search: Optional[str] = None) -> list[dict]:
    """Lists production orders, newest first, with optional filters."""
    return list_orders_page(
        db, skip=skip, limit=limit, client_id=client_id,
        status_id=status_id, search=search,
    )["orders"]


def list_orders_page(db: Session, *, skip: int = 0, limit: int = 100,
                     client_id: Optional[str] = None,
                     status_id: Optional[int] = None,
                     search: Optional[str] = None) -> dict:
    """
    Lists production orders as a real page.

    The filters and the pagination are applied by the database
    (``projects_crud.list_projects_paginated``), not in Python, and the response
    carries the ``total`` of matching rows so a client can render a pager
    instead of inferring "there is more" from a full page.

    ``count`` is kept for backward compatibility with the first version of the
    endpoint, which returned only ``{"orders": [...], "count": n}``.
    """
    rows, total = projects_crud.list_projects_paginated(
        db, skip=skip, limit=limit, client_id=client_id,
        status_id=status_id, search=search,
    )
    orders = [serialize_order(row) for row in rows]
    return {
        "orders": orders,
        "count": len(orders),
        "total": total,
        "skip": skip,
        "limit": limit,
        "has_more": skip + len(orders) < total,
    }


def get_order(db: Session, project_id: str) -> dict:
    """Returns the order with its steps, each annotated with its dependencies."""
    order = require_order(db, project_id)
    steps = tasks_crud.get_tasks_by_project_id_ordered_by_sequence(project_id)
    return {
        "order": serialize_order(order),
        "steps": [annotate_step(db, step) for step in steps],
    }


def update_order(db: Session, project_id: str, payload: ProductionOrderUpdate) -> dict:
    """Partial update of an order header."""
    require_order(db, project_id)

    data = payload.model_dump(exclude={"status"}, exclude_none=True)

    if payload.status:
        data["status_id"] = _require_status_id(db, payload.status, "Project")

    if not data:
        raise ValidationFailed("No field to update.", code="empty_update")

    if "client_id" in data:
        _validate_client(db, data["client_id"])
    if "manager_team_member_id" in data:
        _validate_manager(db, data["manager_team_member_id"])
    _validate_order_dates(data.get("start_date"), data.get("deadline_date"))

    if not projects_crud.update_project(db, project_id, data):
        raise ValidationFailed("Could not update the production order.",
                               code="order_update_failed")

    log_event(db, project_id, "order_updated",
              f"Order header updated: {', '.join(sorted(data))}.")
    return {"project_id": project_id, "updated": sorted(data)}


def delete_order(db: Session, project_id: str) -> dict:
    """Deletes an order and all of its steps (and their dependencies)."""
    require_order(db, project_id)
    if not projects_crud.delete_project_and_tasks(db, project_id):
        raise ValidationFailed("Could not delete the production order.",
                               code="order_delete_failed")
    return {"project_id": project_id, "deleted": True}


# --------------------------------------------------------------------------- #
# Steps
# --------------------------------------------------------------------------- #
def require_step(db: Session, task_id: int) -> dict:
    step = tasks_crud.get_task_by_id(task_id)
    if not step:
        raise StepNotFound(f"Production step {task_id} not found",
                           context={"task_id": task_id})
    return step


def annotate_step(db: Session, step: dict) -> dict:
    """
    Adds the derived fields the production screens need to render a step:
    its predecessors, its successors, and whether it is currently blocked.
    """
    enriched = dict(step)
    predecessors = tasks_crud.get_predecessor_tasks(step["task_id"])
    successors = tasks_crud.get_dependent_tasks(step["task_id"])
    completion_ids = _completion_status_ids(db)

    enriched["depends_on"] = [
        {"task_id": p["task_id"], "task_name": p.get("task_name"),
         "status_id": p.get("status_id"),
         "is_complete": p.get("status_id") in completion_ids}
        for p in predecessors
    ]
    enriched["blocks"] = [
        {"task_id": s["task_id"], "task_name": s.get("task_name")}
        for s in successors
    ]
    enriched["is_blocked"] = any(
        not dep["is_complete"] for dep in enriched["depends_on"]
    )
    return enriched


def add_step(db: Session, project_id: str, payload: ProductionStepCreate,
             *, _skip_order_check: bool = False,
             _defer_dependencies: bool = False) -> dict:
    """
    Adds a production step to an order.

    ``_defer_dependencies`` is used by :func:`create_order`: at that point the
    other steps of the same request do not have ids yet, so a
    ``depends_on_task_ids`` entry may be an *index* into the request's step list
    rather than a real id. Linking is therefore postponed until every step
    exists (see :func:`_link_declared_dependencies`); doing it here would try to
    resolve an index as an id and fail with "step does not belong to order".
    """
    if not _skip_order_check:
        require_order(db, project_id)

    task_data = payload.model_dump(
        exclude={"status", "depends_on_task_ids"}, exclude_none=True
    )
    task_data["project_id"] = project_id

    if payload.status and not task_data.get("status_id"):
        task_data["status_id"] = _require_status_id(db, payload.status, "Task")
    if not task_data.get("status_id"):
        default_id = default_step_status_id(db)
        if default_id is not None:
            task_data["status_id"] = default_id

    task_id = tasks_crud.add_task(_task_payload(task_data))
    if not task_id:
        raise ValidationFailed("Could not add the production step.",
                               code="step_creation_failed")

    if not _defer_dependencies:
        for predecessor in (payload.depends_on_task_ids or []):
            add_dependency(db, project_id, task_id, predecessor)

    recompute_progress(db, project_id)
    log_event(db, project_id, "step_added",
              f"Step '{payload.task_name}' added (task {task_id}).")

    return {"task_id": task_id, "project_id": project_id,
            "task_name": payload.task_name,
            "status_id": task_data.get("status_id")}


def update_step(db: Session, task_id: int, payload: ProductionStepUpdate) -> dict:
    """
    Partial update of a step.

    Business rules enforced here:
      * ``status`` (a name) is resolved to a real ``status_id``;
      * a step cannot be marked *finished* while a predecessor is not finished;
      * ``progress`` is written on the parent order, not on the step row;
      * ``depends_on_task_ids`` replaces the step's predecessors.
    """
    step = require_step(db, task_id)
    project_id = step["project_id"]

    data = payload.model_dump(
        exclude={"status", "progress", "depends_on_task_ids"}, exclude_none=True
    )

    if payload.status and not data.get("status_id"):
        data["status_id"] = _require_status_id(db, payload.status, "Task")

    if "status_id" in data:
        _assert_not_blocked(db, task_id, data["status_id"])

    if not data and payload.progress is None and payload.depends_on_task_ids is None:
        raise ValidationFailed("No field to update.", code="empty_update")

    if data and not tasks_crud.update_task(task_id, _task_payload(data)):
        raise StepNotFound(f"Production step {task_id} not found or unchanged",
                           context={"task_id": task_id})

    if payload.depends_on_task_ids is not None:
        _replace_dependencies(db, project_id, task_id, payload.depends_on_task_ids)

    if payload.progress is not None:
        projects_crud.update_project(db, project_id,
                                     {"progress_percentage": payload.progress})
    else:
        recompute_progress(db, project_id)

    updated = sorted(data)
    if payload.progress is not None:
        updated.append("progress")
    if payload.depends_on_task_ids is not None:
        updated.append("depends_on_task_ids")

    log_event(db, project_id, "step_updated",
              f"Step {task_id} updated: {', '.join(updated)}.")
    return {"task_id": task_id, "project_id": project_id, "updated": updated}


def delete_step(db: Session, task_id: int) -> dict:
    """Deletes a step; its dependency edges go with it (ON DELETE CASCADE)."""
    step = require_step(db, task_id)
    project_id = step["project_id"]

    if not tasks_crud.delete_task(task_id):
        raise StepNotFound(f"Production step {task_id} not found",
                           context={"task_id": task_id})

    recompute_progress(db, project_id)
    log_event(db, project_id, "step_deleted", f"Step {task_id} deleted.")
    return {"task_id": task_id, "project_id": project_id, "deleted": True}


def list_steps(db: Session, project_id: str) -> list[dict]:
    require_order(db, project_id)
    steps = tasks_crud.get_tasks_by_project_id_ordered_by_sequence(project_id)
    return [annotate_step(db, step) for step in steps]


# --------------------------------------------------------------------------- #
# Step dependencies
# --------------------------------------------------------------------------- #
def _project_step_ids(db: Session, project_id: str) -> set[int]:
    return {s["task_id"] for s in
            tasks_crud.get_tasks_by_project_id_ordered_by_sequence(project_id)}


def _would_create_cycle(db: Session, task_id: int, depends_on_task_id: int) -> bool:
    """
    True when adding ``task_id -> depends_on_task_id`` would close a cycle.

    Walks the predecessor chain of ``depends_on_task_id``: if it already reaches
    ``task_id``, the new edge would make the graph cyclic.
    """
    stack = [depends_on_task_id]
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        if current == task_id:
            return True
        if current in seen:
            continue
        seen.add(current)
        stack.extend(p["task_id"] for p in tasks_crud.get_predecessor_tasks(current))
    return False


def add_dependency(db: Session, project_id: str, task_id: int,
                   depends_on_task_id: int) -> dict:
    """
    Declares that ``task_id`` depends on ``depends_on_task_id``.

    Rejects self-dependencies, steps from another order, duplicates and cycles.
    """
    if task_id == depends_on_task_id:
        raise Conflict("A production step cannot depend on itself.",
                       code="self_dependency", context={"task_id": task_id})

    step_ids = _project_step_ids(db, project_id)
    for candidate in (task_id, depends_on_task_id):
        if candidate not in step_ids:
            raise StepNotFound(
                f"Production step {candidate} does not belong to order '{project_id}'.",
                context={"task_id": candidate, "project_id": project_id},
            )

    if _would_create_cycle(db, task_id, depends_on_task_id):
        raise Conflict(
            "This dependency would create a cycle in the production steps.",
            code="dependency_cycle",
            context={"task_id": task_id, "depends_on_task_id": depends_on_task_id},
        )

    if not tasks_crud.add_task_dependency(task_id, depends_on_task_id):
        raise Conflict(
            "This dependency already exists.",
            code="duplicate_dependency",
            context={"task_id": task_id, "depends_on_task_id": depends_on_task_id},
        )

    log_event(db, project_id, "dependency_added",
              f"Step {task_id} now depends on step {depends_on_task_id}.")
    return {"task_id": task_id, "depends_on_task_id": depends_on_task_id,
            "project_id": project_id}


def remove_dependency(db: Session, project_id: str, task_id: int,
                      depends_on_task_id: int) -> dict:
    if not tasks_crud.remove_task_dependency(task_id, depends_on_task_id):
        raise StepNotFound(
            f"No dependency {task_id} -> {depends_on_task_id}.",
            code="dependency_not_found",
            context={"task_id": task_id, "depends_on_task_id": depends_on_task_id},
        )
    log_event(db, project_id, "dependency_removed",
              f"Step {task_id} no longer depends on step {depends_on_task_id}.")
    return {"task_id": task_id, "depends_on_task_id": depends_on_task_id,
            "project_id": project_id, "deleted": True}


def _replace_dependencies(db: Session, project_id: str, task_id: int,
                          desired: Iterable[int]) -> None:
    """Makes the step's predecessor set exactly ``desired``."""
    desired_set = {int(x) for x in desired}
    current = {p["task_id"] for p in tasks_crud.get_predecessor_tasks(task_id)}

    for obsolete in current - desired_set:
        tasks_crud.remove_task_dependency(task_id, obsolete)
    for new in desired_set - current:
        add_dependency(db, project_id, task_id, new)


def _assert_not_blocked(db: Session, task_id: int, target_status_id: int) -> None:
    """
    A step cannot be marked *finished* while a predecessor is still open.

    Starting a step early is allowed (parallel preparation is normal in
    production); only the completion transition is gated, which is the rule the
    shop floor actually relies on.
    """
    if target_status_id not in _completion_status_ids(db):
        return

    completion_ids = _completion_status_ids(db)
    blocking = [
        p for p in tasks_crud.get_predecessor_tasks(task_id)
        if p.get("status_id") not in completion_ids
    ]
    if blocking:
        raise Conflict(
            "This step cannot be completed before its predecessors are finished.",
            code="step_blocked",
            context={
                "task_id": task_id,
                "blocking_steps": [
                    {"task_id": p["task_id"], "task_name": p.get("task_name")}
                    for p in blocking
                ],
            },
        )


def list_dependencies(db: Session, project_id: str) -> dict:
    """Returns the dependency graph of an order as edges + adjacency."""
    require_order(db, project_id)
    steps = tasks_crud.get_tasks_by_project_id_ordered_by_sequence(project_id)
    edges = []
    for step in steps:
        for predecessor in tasks_crud.get_predecessor_tasks(step["task_id"]):
            edges.append({
                "task_id": step["task_id"],
                "task_name": step.get("task_name"),
                "depends_on_task_id": predecessor["task_id"],
                "depends_on_task_name": predecessor.get("task_name"),
            })
    return {"project_id": project_id, "edges": edges, "edge_count": len(edges)}


# --------------------------------------------------------------------------- #
# Progress
# --------------------------------------------------------------------------- #
def recompute_progress(db: Session, project_id: str) -> Optional[int]:
    """
    Derives the order progress from its steps and stores it.

    Progress is the share of steps whose status is a completion status. An order
    without steps keeps whatever value it has (0 for a fresh order), so creating
    an order never overwrites a value the caller set on purpose.
    """
    steps = tasks_crud.get_tasks_by_project_id_ordered_by_sequence(project_id)
    if not steps:
        return None

    completion_ids = _completion_status_ids(db)
    done = sum(1 for s in steps if s.get("status_id") in completion_ids)
    progress = int(round(done * 100 / len(steps)))

    projects_crud.update_project(db, project_id, {"progress_percentage": progress})
    return progress


# --------------------------------------------------------------------------- #
# Audit trail
# --------------------------------------------------------------------------- #
def log_event(db: Session, project_id: str, action: str, details: str,
              user_id: Optional[str] = None) -> None:
    """
    Records a production event in ``activity_log``.

    Never raises: an audit-trail failure must not roll back a business
    operation that already succeeded.
    """
    try:
        activity_logs_crud.add_activity_log({
            "user_id": user_id,
            "action_type": f"production.{action}",
            "details": details,
            "related_entity_type": "Project",
            "related_entity_id": project_id,
        })
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("Could not write production audit log for %s: %s", project_id, exc)


def list_events(db: Session, project_id: str, limit: int = 100) -> list[dict]:
    """Returns the audit trail of an order, newest first."""
    require_order(db, project_id)
    rows = activity_logs_crud.get_activity_logs(limit=500, offset=0) or []
    events = [
        row for row in rows
        if row.get("related_entity_type") == "Project"
        and row.get("related_entity_id") == project_id
    ]
    return events[:limit]


# --------------------------------------------------------------------------- #
# Order summary / timeline
# --------------------------------------------------------------------------- #
def get_order_summary(db: Session, project_id: str) -> dict:
    """
    The dashboard payload of one order: counts, progress, overdue and blocked
    steps, and the next step to work on.
    """
    order = require_order(db, project_id)
    steps = tasks_crud.get_tasks_by_project_id_ordered_by_sequence(project_id)
    completion_ids = _completion_status_ids(db)
    today = date.today()

    annotated = [annotate_step(db, step) for step in steps]
    done = [s for s in annotated if s.get("status_id") in completion_ids]
    blocked = [s for s in annotated if s["is_blocked"] and s.get("status_id") not in completion_ids]

    overdue = []
    for step in annotated:
        due = step.get("due_date")
        if not due or step.get("status_id") in completion_ids:
            continue
        try:
            due_date = date.fromisoformat(str(due)[:10])
        except ValueError:
            continue
        if due_date < today:
            overdue.append(step)

    next_step = next(
        (s for s in annotated
         if s.get("status_id") not in completion_ids and not s["is_blocked"]),
        None,
    )

    return {
        "project_id": project_id,
        "project_name": order.get("project_name"),
        "status_id": order.get("status_id"),
        "progress_percentage": order.get("progress_percentage") or 0,
        "start_date": order.get("start_date"),
        "deadline_date": order.get("deadline_date"),
        "budget": order.get("budget"),
        "step_count": len(annotated),
        "completed_step_count": len(done),
        "blocked_step_count": len(blocked),
        "overdue_step_count": len(overdue),
        "overdue_steps": [{"task_id": s["task_id"], "task_name": s.get("task_name"),
                           "due_date": s.get("due_date")} for s in overdue],
        "next_step": ({"task_id": next_step["task_id"],
                       "task_name": next_step.get("task_name")} if next_step else None),
        "is_complete": bool(annotated) and len(done) == len(annotated),
    }


def get_order_timeline(db: Session, project_id: str) -> dict:
    """
    The steps in execution order with their dependency state, ready to be
    rendered as a Gantt-like timeline.
    """
    require_order(db, project_id)
    steps = tasks_crud.get_tasks_by_project_id_ordered_by_sequence(project_id)
    completion_ids = _completion_status_ids(db)

    timeline = []
    for position, step in enumerate(steps, start=1):
        annotated = annotate_step(db, step)
        timeline.append({
            "position": position,
            "task_id": step["task_id"],
            "task_name": step.get("task_name"),
            "status_id": step.get("status_id"),
            "is_complete": step.get("status_id") in completion_ids,
            "is_blocked": annotated["is_blocked"],
            "depends_on": annotated["depends_on"],
            "due_date": step.get("due_date"),
            "estimated_hours": step.get("estimated_hours"),
            "actual_hours_spent": step.get("actual_hours_spent"),
        })
    return {"project_id": project_id, "timeline": timeline}


# --------------------------------------------------------------------------- #
# Production report / export
# --------------------------------------------------------------------------- #
# Column order of the CSV export. Declared once so the header and the rows
# cannot drift apart.
REPORT_CSV_COLUMNS = (
    "section", "position", "task_id", "task_name", "status_id", "is_complete",
    "is_blocked", "is_overdue", "due_date", "estimated_hours",
    "actual_hours_spent", "depends_on",
)


def build_order_report(db: Session, project_id: str) -> dict:
    """
    The full production report of one order, as a plain dict.

    This is what a producer hands to a customer or files internally: the order
    header, the derived progress, the step-by-step state with the overdue and
    blocked flags, the dependency edges, and the milestones. It is built from
    the same helpers the dashboard uses (``get_order_summary``,
    ``get_order_timeline``, ``list_dependencies``, ``list_milestones``) so the
    report can never disagree with what the screens show.

    The result is JSON-serialisable as-is; :func:`order_report_to_csv` renders
    the same data as a spreadsheet.
    """
    order = require_order(db, project_id)
    summary = get_order_summary(db, project_id)
    timeline = get_order_timeline(db, project_id)["timeline"]
    dependencies = list_dependencies(db, project_id)
    milestones = list_milestones(db, project_id)

    overdue_ids = {s["task_id"] for s in summary["overdue_steps"]}
    for row in timeline:
        row["is_overdue"] = row["task_id"] in overdue_ids

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "order": {
            "project_id": project_id,
            "project_name": order.get("project_name"),
            "client_id": order.get("client_id"),
            "status_id": order.get("status_id"),
            "start_date": _iso(order.get("start_date")),
            "deadline_date": _iso(order.get("deadline_date")),
            "budget": order.get("budget"),
            "priority": order.get("priority"),
        },
        "progress": {
            "progress_percentage": summary["progress_percentage"],
            "step_count": summary["step_count"],
            "completed_step_count": summary["completed_step_count"],
            "blocked_step_count": summary["blocked_step_count"],
            "overdue_step_count": summary["overdue_step_count"],
            "is_complete": summary["is_complete"],
            "next_step": summary["next_step"],
        },
        "steps": timeline,
        "dependencies": dependencies["edges"],
        "milestones": milestones,
    }


def order_report_to_csv(report: dict) -> str:
    """
    Renders a report as CSV (one row per step, then one row per milestone).

    A ``section`` column separates the two blocks so the file stays a single
    valid CSV table instead of two tables glued together. Values are written
    with the stdlib ``csv`` module, so a step name containing a comma, a quote
    or a newline is escaped correctly.
    """
    import csv
    import io

    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=REPORT_CSV_COLUMNS,
                            extrasaction="ignore")
    writer.writeheader()

    for step in report["steps"]:
        writer.writerow({
            "section": "step",
            "position": step.get("position"),
            "task_id": step.get("task_id"),
            "task_name": step.get("task_name"),
            "status_id": step.get("status_id"),
            "is_complete": step.get("is_complete"),
            "is_blocked": step.get("is_blocked"),
            "is_overdue": step.get("is_overdue"),
            "due_date": step.get("due_date"),
            "estimated_hours": step.get("estimated_hours"),
            "actual_hours_spent": step.get("actual_hours_spent"),
            "depends_on": " ".join(
                str(d.get("task_id")) for d in (step.get("depends_on") or [])
            ),
        })

    for milestone in report["milestones"]:
        writer.writerow({
            "section": "milestone",
            "task_id": milestone.get("milestone_id"),
            "task_name": milestone.get("milestone_name"),
            "status_id": milestone.get("status_id"),
            "due_date": _iso(milestone.get("due_date")),
        })

    return buffer.getvalue()


# --------------------------------------------------------------------------- #
# Milestones
# --------------------------------------------------------------------------- #
def list_milestones(db: Session, project_id: str) -> list[dict]:
    from app.db.cruds.projects import milestones_crud

    require_order(db, project_id)
    return milestones_crud.get_milestones_for_project(project_id)


def add_milestone(db: Session, project_id: str, payload: MilestoneCreate) -> dict:
    from app.db.cruds.projects import milestones_crud

    require_order(db, project_id)

    status_id = payload.status_id
    if payload.status and not status_id:
        status_id = _require_status_id(db, payload.status, "Project")
    if not status_id:
        status_id = default_order_status_id(db)
    if not status_id:
        raise ValidationFailed(
            "No status available for the milestone; seed the production statuses first.",
            code="missing_status",
        )

    milestone_id = milestones_crud.add_milestone({
        "project_id": project_id,
        "milestone_name": payload.milestone_name,
        "description": payload.description,
        "due_date": _iso(payload.due_date),
        "status_id": status_id,
    })
    if not milestone_id:
        raise ValidationFailed("Could not create the milestone.",
                               code="milestone_creation_failed")

    log_event(db, project_id, "milestone_added",
              f"Milestone '{payload.milestone_name}' added (id {milestone_id}).")
    return {"milestone_id": milestone_id, "project_id": project_id,
            "milestone_name": payload.milestone_name}


def update_milestone(db: Session, project_id: str, milestone_id: int,
                     payload: MilestoneUpdate) -> dict:
    from app.db.cruds.projects import milestones_crud

    require_order(db, project_id)
    current = milestones_crud.get_milestone_by_id(milestone_id)
    if not current or current.get("project_id") != project_id:
        raise MilestoneNotFound(f"Milestone {milestone_id} not found in this order.",
                                context={"milestone_id": milestone_id})

    data = payload.model_dump(exclude={"status"}, exclude_none=True)
    if payload.status:
        data["status_id"] = _require_status_id(db, payload.status, "Project")
    if not data:
        raise ValidationFailed("No field to update.", code="empty_update")

    # The CRUD requires the full set of fields, so merge with the current row.
    merged = {
        "milestone_name": data.get("milestone_name", current.get("milestone_name")),
        "description": data.get("description", current.get("description")),
        "due_date": _iso(data.get("due_date", current.get("due_date"))),
        "status_id": data.get("status_id", current.get("status_id")),
    }
    if not milestones_crud.update_milestone(milestone_id, merged):
        raise ValidationFailed("Could not update the milestone.",
                               code="milestone_update_failed")

    log_event(db, project_id, "milestone_updated",
              f"Milestone {milestone_id} updated: {', '.join(sorted(data))}.")
    return {"milestone_id": milestone_id, "project_id": project_id,
            "updated": sorted(data)}


def delete_milestone(db: Session, project_id: str, milestone_id: int) -> dict:
    from app.db.cruds.projects import milestones_crud

    require_order(db, project_id)
    current = milestones_crud.get_milestone_by_id(milestone_id)
    if not current or current.get("project_id") != project_id:
        raise MilestoneNotFound(f"Milestone {milestone_id} not found in this order.",
                                context={"milestone_id": milestone_id})

    if not milestones_crud.delete_milestone(milestone_id):
        raise MilestoneNotFound(f"Milestone {milestone_id} not found.",
                                context={"milestone_id": milestone_id})

    log_event(db, project_id, "milestone_deleted", f"Milestone {milestone_id} deleted.")
    return {"milestone_id": milestone_id, "project_id": project_id, "deleted": True}


# --------------------------------------------------------------------------- #
# Project KPIs
# --------------------------------------------------------------------------- #
def list_kpis(db: Session, project_id: str) -> list[dict]:
    from app.db.cruds.projects import kpis_crud

    require_order(db, project_id)
    return kpis_crud.get_kpis_for_project(project_id)


def add_kpi(db: Session, project_id: str, payload: ProjectKpiCreate) -> dict:
    from app.db.cruds.projects import kpis_crud

    require_order(db, project_id)
    kpi_id = kpis_crud.add_kpi_to_project({
        "project_id": project_id,
        "name": payload.name,
        "value": payload.value,
        "target": payload.target,
        "unit": payload.unit,
        "trend": payload.trend,
    })
    if not kpi_id:
        raise ValidationFailed("Could not create the KPI.", code="kpi_creation_failed")

    log_event(db, project_id, "kpi_added", f"KPI '{payload.name}' added (id {kpi_id}).")
    return {"kpi_id": kpi_id, "project_id": project_id, "name": payload.name}


def update_kpi(db: Session, project_id: str, kpi_id: int,
               payload: ProjectKpiUpdate) -> dict:
    from app.db.cruds.projects import kpis_crud

    require_order(db, project_id)
    current = kpis_crud.get_kpi_by_id(kpi_id)
    if not current or current.get("project_id") != project_id:
        raise KpiNotFound(f"KPI {kpi_id} not found in this order.",
                          context={"kpi_id": kpi_id})

    data = payload.model_dump(exclude_none=True)
    if not data:
        raise ValidationFailed("No field to update.", code="empty_update")

    if not kpis_crud.update_kpi(kpi_id, data):
        raise ValidationFailed("Could not update the KPI.", code="kpi_update_failed")

    log_event(db, project_id, "kpi_updated",
              f"KPI {kpi_id} updated: {', '.join(sorted(data))}.")
    return {"kpi_id": kpi_id, "project_id": project_id, "updated": sorted(data)}


def delete_kpi(db: Session, project_id: str, kpi_id: int) -> dict:
    from app.db.cruds.projects import kpis_crud

    require_order(db, project_id)
    current = kpis_crud.get_kpi_by_id(kpi_id)
    if not current or current.get("project_id") != project_id:
        raise KpiNotFound(f"KPI {kpi_id} not found in this order.",
                          context={"kpi_id": kpi_id})

    if not kpis_crud.delete_kpi(kpi_id):
        raise KpiNotFound(f"KPI {kpi_id} not found.", context={"kpi_id": kpi_id})

    log_event(db, project_id, "kpi_deleted", f"KPI {kpi_id} deleted.")
    return {"kpi_id": kpi_id, "project_id": project_id, "deleted": True}


__all__ = [
    "serialize_order",
    "list_statuses",
    "resolve_status_id",
    "default_order_status_id",
    "default_step_status_id",
    "require_order",
    "require_step",
    "create_order",
    "list_orders",
    "list_orders_page",
    "get_order",
    "update_order",
    "delete_order",
    "add_step",
    "update_step",
    "delete_step",
    "list_steps",
    "annotate_step",
    "add_dependency",
    "remove_dependency",
    "list_dependencies",
    "recompute_progress",
    "log_event",
    "list_events",
    "get_order_summary",
    "get_order_timeline",
    "build_order_report",
    "order_report_to_csv",
    "REPORT_CSV_COLUMNS",
    "list_milestones",
    "add_milestone",
    "update_milestone",
    "delete_milestone",
    "list_kpis",
    "add_kpi",
    "update_kpi",
    "delete_kpi",
]
