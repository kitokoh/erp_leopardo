"""
Production steps — the rows of `tasks` that make up an order.

Routes
------
GET    /orders/{order_id}/steps
POST   /orders/{order_id}/steps
PATCH  /orders/{order_id}/steps/{step_id}
DELETE /orders/{order_id}/steps/{step_id}

Every route validates that the step belongs to the order in the path, so a
client cannot mutate a step of another order by guessing its id.
"""

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.db.session_manager import get_db
from app.production import service
from app.production.errors import StepNotFound
from app.production.schemas import ProductionStepCreate, ProductionStepUpdate

from .common import (
    CurrentUser,
    get_current_active_user,
    handle_domain_errors,
    require_production_read,
    require_production_write,
)

router = APIRouter(prefix="/orders/{order_id}/steps", tags=["Production · Steps"])


def _require_step_in_order(db: Session, order_id: str, step_id: int) -> dict:
    """Loads a step and asserts it belongs to ``order_id``."""
    step = service.require_step(db, step_id)
    if step.get("project_id") != order_id:
        raise StepNotFound(
            f"Production step {step_id} does not belong to order '{order_id}'.",
            context={"task_id": step_id, "project_id": order_id},
        )
    return step


@router.get("", summary="List the production steps of an order",
            dependencies=[Depends(require_production_read)])
@handle_domain_errors
async def list_steps(
    order_id: str,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    return {"project_id": order_id, "steps": service.list_steps(db, order_id)}


@router.post("", status_code=status.HTTP_201_CREATED,
             summary="Add a production step to an order",
             dependencies=[Depends(require_production_write)])
@handle_domain_errors
async def add_step(
    order_id: str,
    payload: ProductionStepCreate,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    return service.add_step(db, order_id, payload)


@router.patch("/{step_id}", summary="Update a production step",
              dependencies=[Depends(require_production_write)])
@handle_domain_errors
async def update_step(
    order_id: str,
    step_id: int,
    payload: ProductionStepUpdate,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    _require_step_in_order(db, order_id, step_id)
    return service.update_step(db, step_id, payload)


@router.delete("/{step_id}", summary="Delete a production step",
               dependencies=[Depends(require_production_write)])
@handle_domain_errors
async def delete_step(
    order_id: str,
    step_id: int,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    _require_step_in_order(db, order_id, step_id)
    return service.delete_step(db, step_id)
