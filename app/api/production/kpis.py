"""
Project KPIs — measured indicators attached to a production order.

Routes
------
GET    /orders/{order_id}/kpis
POST   /orders/{order_id}/kpis
PATCH  /orders/{order_id}/kpis/{kpi_id}
DELETE /orders/{order_id}/kpis/{kpi_id}

The `kp_is` table already existed but every CRUD function was a stub returning
an empty result, so the KPI panel of the order detail screen was always empty.
The CRUD is now real and these routes expose it.
"""

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.db.session_manager import get_db
from app.production import service
from app.production.schemas import ProjectKpiCreate, ProjectKpiUpdate

from .common import (
    CurrentUser,
    get_current_active_user,
    handle_domain_errors,
    require_production_read,
    require_production_write,
)

router = APIRouter(prefix="/orders/{order_id}/kpis", tags=["Production · KPIs"])


@router.get("", summary="List the KPIs of an order",
            dependencies=[Depends(require_production_read)])
@handle_domain_errors
async def list_kpis(
    order_id: str,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    return {"project_id": order_id, "kpis": service.list_kpis(db, order_id)}


@router.post("", status_code=status.HTTP_201_CREATED,
             summary="Add a KPI to an order",
             dependencies=[Depends(require_production_write)])
@handle_domain_errors
async def add_kpi(
    order_id: str,
    payload: ProjectKpiCreate,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    return service.add_kpi(db, order_id, payload)


@router.patch("/{kpi_id}", summary="Update a KPI",
              dependencies=[Depends(require_production_write)])
@handle_domain_errors
async def update_kpi(
    order_id: str,
    kpi_id: int,
    payload: ProjectKpiUpdate,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    return service.update_kpi(db, order_id, kpi_id, payload)


@router.delete("/{kpi_id}", summary="Delete a KPI",
               dependencies=[Depends(require_production_write)])
@handle_domain_errors
async def delete_kpi(
    order_id: str,
    kpi_id: int,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    return service.delete_kpi(db, order_id, kpi_id)
