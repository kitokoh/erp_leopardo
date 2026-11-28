"""
Milestones — dated checkpoints of a production order.

Routes
------
GET    /orders/{order_id}/milestones
POST   /orders/{order_id}/milestones
PATCH  /orders/{order_id}/milestones/{milestone_id}
DELETE /orders/{order_id}/milestones/{milestone_id}

The `milestones` table did not exist in any migration, so the CRUD silently
returned empty results. It is created by Alembic c8a2d3e4f5b7 and these routes
make it reachable from the platform.
"""

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.db.session_manager import get_db
from app.production import service
from app.production.schemas import MilestoneCreate, MilestoneUpdate

from .common import (
    CurrentUser,
    get_current_active_user,
    handle_domain_errors,
    require_production_read,
    require_production_write,
)

router = APIRouter(prefix="/orders/{order_id}/milestones",
                   tags=["Production · Milestones"])


@router.get("", summary="List the milestones of an order",
            dependencies=[Depends(require_production_read)])
@handle_domain_errors
async def list_milestones(
    order_id: str,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    return {"project_id": order_id,
            "milestones": service.list_milestones(db, order_id)}


@router.post("", status_code=status.HTTP_201_CREATED,
             summary="Add a milestone to an order",
             dependencies=[Depends(require_production_write)])
@handle_domain_errors
async def add_milestone(
    order_id: str,
    payload: MilestoneCreate,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    return service.add_milestone(db, order_id, payload)


@router.patch("/{milestone_id}", summary="Update a milestone",
              dependencies=[Depends(require_production_write)])
@handle_domain_errors
async def update_milestone(
    order_id: str,
    milestone_id: int,
    payload: MilestoneUpdate,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    return service.update_milestone(db, order_id, milestone_id, payload)


@router.delete("/{milestone_id}", summary="Delete a milestone",
               dependencies=[Depends(require_production_write)])
@handle_domain_errors
async def delete_milestone(
    order_id: str,
    milestone_id: int,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    return service.delete_milestone(db, order_id, milestone_id)
