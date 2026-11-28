"""
Step dependencies — the execution order of the production steps.

Routes
------
GET    /orders/{order_id}/steps/{step_id}/dependencies
POST   /orders/{order_id}/steps/{step_id}/dependencies
DELETE /orders/{order_id}/steps/{step_id}/dependencies/{depends_on_id}
GET    /orders/{order_id}/dependencies        (whole graph of the order)

The persistence layer (``task_dependencies``) was already real, but nothing
exposed it: a client could not declare that "Fabrication" must wait for
"Approvisionnement". These routes close that gap, and the service enforces the
rules that make the graph usable: no self-dependency, no cross-order edge, no
duplicate, no cycle, and a step cannot be completed while a predecessor is open.
"""

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.db.session_manager import get_db
from app.production import service
from app.production.errors import StepNotFound
from app.production.schemas import StepDependencyCreate

from .common import (
    CurrentUser,
    get_current_active_user,
    handle_domain_errors,
    require_production_read,
    require_production_write,
)

router = APIRouter(prefix="/orders/{order_id}", tags=["Production · Dependencies"])


def _require_step_in_order(db: Session, order_id: str, step_id: int) -> dict:
    step = service.require_step(db, step_id)
    if step.get("project_id") != order_id:
        raise StepNotFound(
            f"Production step {step_id} does not belong to order '{order_id}'.",
            context={"task_id": step_id, "project_id": order_id},
        )
    return step


@router.get("/dependencies", summary="Dependency graph of an order",
            dependencies=[Depends(require_production_read)])
@handle_domain_errors
async def list_order_dependencies(
    order_id: str,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    return service.list_dependencies(db, order_id)


@router.get("/steps/{step_id}/dependencies",
            summary="Predecessors and successors of a step",
            dependencies=[Depends(require_production_read)])
@handle_domain_errors
async def list_step_dependencies(
    order_id: str,
    step_id: int,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    _require_step_in_order(db, order_id, step_id)
    annotated = service.annotate_step(db, service.require_step(db, step_id))
    return {
        "project_id": order_id,
        "task_id": step_id,
        "depends_on": annotated["depends_on"],
        "blocks": annotated["blocks"],
        "is_blocked": annotated["is_blocked"],
    }


@router.post("/steps/{step_id}/dependencies", status_code=status.HTTP_201_CREATED,
             summary="Declare that a step depends on another one",
             dependencies=[Depends(require_production_write)])
@handle_domain_errors
async def add_step_dependency(
    order_id: str,
    step_id: int,
    payload: StepDependencyCreate,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    _require_step_in_order(db, order_id, step_id)
    return service.add_dependency(db, order_id, step_id, payload.depends_on_task_id)


@router.delete("/steps/{step_id}/dependencies/{depends_on_id}",
               summary="Remove a step dependency",
               dependencies=[Depends(require_production_write)])
@handle_domain_errors
async def remove_step_dependency(
    order_id: str,
    step_id: int,
    depends_on_id: int,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    _require_step_in_order(db, order_id, step_id)
    return service.remove_dependency(db, order_id, step_id, depends_on_id)
