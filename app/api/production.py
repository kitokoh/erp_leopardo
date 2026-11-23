"""
Production management API.

Business context
----------------
The platform is B2B. A company account can be a reseller (grossiste) OR a
producer that manufactures in-house. When the account declares that it produces
itself and asks for production-management tools, the flow that must be covered
end to end is:

    1. Win / take on a project (a "production order").
    2. Capture everything needed to run it (client, manager, dates, budget,
       priority, status, and the ordered list of production steps).
    3. Manage the project from the platform (progress, status, steps, delete).

Before this router existed, that flow was only reachable through the PyQt
desktop GUI (app/project_management/**) and was NOT exposed by the FastAPI
server at all — the API had no project/production route. This module exposes it
so the flow can be driven from the platform/API.

Data model
----------
* A production order IS a row in `projects` (see app/models/db/projects/project.py).
* Its production steps ARE rows in `tasks` linked by `project_id`
  (see app/models/db/misc/tasks.py). There is no separate "production order"
  table; the GUI uses the same two tables.
"""

import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.session_manager import get_db
from app.db.cruds.projects import projects_crud, tasks_crud
from app.db.cruds.misc import status_settings_crud
from .auth import get_current_active_user
from .models import UserInDB

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/production",
    tags=["Production Management"],
    responses={404: {"description": "Not found"}},
)


# --------------------------------------------------------------------------- #
# Schemas
# --------------------------------------------------------------------------- #
class ProductionOrderCreate(BaseModel):
    """Everything needed to open a production order (a won project)."""
    project_name: str = Field(..., min_length=1, description="Name / reference of the production order")
    client_id: str = Field(..., description="Client the order is for")
    description: Optional[str] = None
    start_date: Optional[str] = None
    deadline_date: Optional[str] = None
    budget: Optional[float] = None
    status_id: Optional[int] = None
    manager_team_member_id: Optional[int] = None
    priority: Optional[int] = 0
    # Optional initial production steps, in execution order.
    steps: Optional[List[str]] = Field(
        default=None,
        description="Ordered list of production step names to create with the order",
    )


class ProductionOrderUpdate(BaseModel):
    project_name: Optional[str] = None
    description: Optional[str] = None
    start_date: Optional[str] = None
    deadline_date: Optional[str] = None
    budget: Optional[float] = None
    status_id: Optional[int] = None
    manager_team_member_id: Optional[int] = None
    priority: Optional[int] = None
    progress_percentage: Optional[int] = Field(default=None, ge=0, le=100)


class ProductionStepCreate(BaseModel):
    task_name: str = Field(..., min_length=1)
    description: Optional[str] = None
    status_id: Optional[int] = None
    assignee_team_member_id: Optional[int] = None
    reporter_team_member_id: Optional[int] = None
    due_date: Optional[str] = None
    priority: Optional[int] = 0
    estimated_hours: Optional[float] = None
    actual_hours_spent: Optional[float] = 0.0
    parent_task_id: Optional[int] = None


class ProductionStepUpdate(BaseModel):
    task_name: Optional[str] = None
    description: Optional[str] = None
    status_id: Optional[int] = None
    # Convenience aliases used by the production screens: `status` is the
    # status NAME (e.g. "En cours") and `progress` is a 0-100 percentage that
    # is stored on the parent order. Without them the UI's natural payload
    # ({"status": "En cours", "progress": 50}) was rejected with
    # "No field to update".
    status: Optional[str] = Field(default=None, description="Status name, e.g. 'En cours'")
    progress: Optional[int] = Field(default=None, ge=0, le=100, description="Order progress percentage")
    assignee_team_member_id: Optional[int] = None
    reporter_team_member_id: Optional[int] = None
    due_date: Optional[str] = None
    priority: Optional[int] = None
    estimated_hours: Optional[float] = None
    actual_hours_spent: Optional[float] = None
    parent_task_id: Optional[int] = None
    completed_at: Optional[str] = None


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _clean_project(project: dict) -> dict:
    """Drops SQLAlchemy internal state from a model __dict__."""
    return {k: v for k, v in project.items() if not k.startswith("_")}


def _require_project(db: Session, project_id: str) -> dict:
    project = projects_crud.get_project_by_id(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail=f"Production order '{project_id}' not found")
    return project


def _default_step_status_id() -> Optional[int]:
    """
    The 'A faire' status for production steps, so a new step is never created
    with a NULL status (the production screens cannot render such a step).
    """
    for name in ("A faire", "À faire", "Planning"):
        found = status_settings_crud.get_status_setting_by_name(name, "Task")
        if found:
            return found["status_id"]
    return None


def _resolve_step_status_id(status_name: str) -> Optional[int]:
    """Maps a status NAME (as sent by the UI) to its status_id for steps."""
    found = status_settings_crud.get_status_setting_by_name(status_name, "Task")
    return found["status_id"] if found else None


# --------------------------------------------------------------------------- #
# Reference data
# --------------------------------------------------------------------------- #
@router.get("/statuses", summary="List statuses usable for production orders / steps")
async def list_production_statuses(
    status_type: str = Query("Project", description="'Project' for orders, 'Task' for steps"),
    current_user: UserInDB = Depends(get_current_active_user),
):
    """
    Returns the statuses configured for production orders ('Project') or for
    production steps ('Task'). The GUI needs these to populate its dropdowns;
    without them a newly created order has no valid status_id.
    """
    statuses = status_settings_crud.get_all_status_settings(type_filter=status_type)
    return {"status_type": status_type, "statuses": statuses or []}


# --------------------------------------------------------------------------- #
# Production orders (projects)
# --------------------------------------------------------------------------- #
@router.post("/orders", status_code=status.HTTP_201_CREATED,
             summary="Open a production order (win a project)")
async def create_production_order(
    payload: ProductionOrderCreate,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    """
    Step 1 + 2 of the flow: the company has won a project and captures
    everything needed to run it. Optionally creates the ordered production
    steps in the same call.
    """
    project_data = payload.model_dump(exclude={"steps"}, exclude_none=True)

    # Default to the 'Planning' status when the caller did not pick one, so the
    # order is never created with a NULL status (which the GUI cannot display).
    if not project_data.get("status_id"):
        planning = status_settings_crud.get_status_setting_by_name("Planning", "Project")
        if planning:
            project_data["status_id"] = planning["status_id"]

    project_id = projects_crud.add_project(db, project_data)
    if not project_id:
        raise HTTPException(status_code=400, detail="Could not create the production order")

    created_steps = []
    default_step_status = _default_step_status_id()
    for step_name in (payload.steps or []):
        step_data = {"project_id": project_id, "task_name": step_name}
        if default_step_status:
            step_data["status_id"] = default_step_status
        task_id = tasks_crud.add_task(step_data)
        if task_id:
            created_steps.append({"task_id": task_id, "task_name": step_name})

    return {
        "project_id": project_id,
        "project_name": payload.project_name,
        "steps": created_steps,
    }


@router.get("/orders", summary="List production orders")
async def list_production_orders(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    client_id: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    if client_id:
        projects = projects_crud.get_projects_by_client_id(db, client_id)
        return {"orders": [_clean_project(p) for p in projects[skip:skip + limit]]}
    projects = projects_crud.get_all_projects(db, skip=skip, limit=limit)
    return {"orders": [_clean_project(p) for p in projects]}


@router.get("/orders/{project_id}", summary="Get a production order with its steps")
async def get_production_order(
    project_id: str,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    project = _require_project(db, project_id)
    steps = tasks_crud.get_tasks_by_project_id_ordered_by_sequence(project_id)
    return {"order": _clean_project(project), "steps": steps}


@router.patch("/orders/{project_id}", summary="Update a production order")
async def update_production_order(
    project_id: str,
    payload: ProductionOrderUpdate,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    _require_project(db, project_id)
    data = payload.model_dump(exclude_none=True)
    if not data:
        raise HTTPException(status_code=400, detail="No field to update")
    if not projects_crud.update_project(db, project_id, data):
        raise HTTPException(status_code=400, detail="Could not update the production order")
    return {"project_id": project_id, "updated": list(data.keys())}


@router.delete("/orders/{project_id}", summary="Delete a production order and its steps")
async def delete_production_order(
    project_id: str,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    _require_project(db, project_id)
    if not projects_crud.delete_project_and_tasks(db, project_id):
        raise HTTPException(status_code=400, detail="Could not delete the production order")
    return {"project_id": project_id, "deleted": True}


# --------------------------------------------------------------------------- #
# Production steps (tasks)
# --------------------------------------------------------------------------- #
@router.get("/orders/{project_id}/steps", summary="List the production steps of an order")
async def list_production_steps(
    project_id: str,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    _require_project(db, project_id)
    return {"steps": tasks_crud.get_tasks_by_project_id_ordered_by_sequence(project_id)}


@router.post("/orders/{project_id}/steps", status_code=status.HTTP_201_CREATED,
             summary="Add a production step to an order")
async def add_production_step(
    project_id: str,
    payload: ProductionStepCreate,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    _require_project(db, project_id)
    task_data = payload.model_dump(exclude_none=True)
    task_data["project_id"] = project_id
    if not task_data.get("status_id"):
        default_status = _default_step_status_id()
        if default_status:
            task_data["status_id"] = default_status
    task_id = tasks_crud.add_task(task_data)
    if not task_id:
        raise HTTPException(status_code=400, detail="Could not add the production step")
    return {"task_id": task_id, "project_id": project_id, "task_name": payload.task_name}


@router.patch("/steps/{task_id}", summary="Update a production step")
async def update_production_step(
    task_id: int,
    payload: ProductionStepUpdate,
    db: Session = Depends(get_db),
    current_user: UserInDB = Depends(get_current_active_user),
):
    data = payload.model_dump(exclude_none=True)

    # `status` (a name) is translated to the real status_id of a step.
    status_name = data.pop("status", None)
    if status_name and not data.get("status_id"):
        resolved = _resolve_step_status_id(status_name)
        if resolved is None:
            raise HTTPException(
                status_code=400,
                detail=f"Unknown production step status '{status_name}'",
            )
        data["status_id"] = resolved

    # `progress` belongs to the parent order, not to the step row.
    progress = data.pop("progress", None)

    if not data and progress is None:
        raise HTTPException(status_code=400, detail="No field to update")

    if data and not tasks_crud.update_task(task_id, data):
        raise HTTPException(status_code=404, detail=f"Production step {task_id} not found or unchanged")

    if progress is not None:
        step = tasks_crud.get_task_by_id(task_id)
        if not step:
            raise HTTPException(status_code=404, detail=f"Production step {task_id} not found")
        projects_crud.update_project(db, step["project_id"], {"progress_percentage": progress})

    updated = list(data.keys())
    if progress is not None:
        updated.append("progress")
    return {"task_id": task_id, "updated": updated}


@router.delete("/steps/{task_id}", summary="Delete a production step")
async def delete_production_step(
    task_id: int,
    current_user: UserInDB = Depends(get_current_active_user),
):
    if not tasks_crud.delete_task(task_id):
        raise HTTPException(status_code=404, detail=f"Production step {task_id} not found")
    return {"task_id": task_id, "deleted": True}
