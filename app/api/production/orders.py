"""
Production orders — a won project, and everything needed to run it.

Routes
------
GET    /orders                 list (filters: client_id, status_id, search)
POST   /orders                 win a project: capture the order + its steps
GET    /orders/{order_id}      the order with its steps and their dependencies
PATCH  /orders/{order_id}      update the order header
DELETE /orders/{order_id}      delete the order and its steps
GET    /orders/{order_id}/summary    dashboard payload (counts, next step, ...)
GET    /orders/{order_id}/timeline   steps in execution order
GET    /orders/{order_id}/events     audit trail
GET    /orders/{order_id}/report     full production report (JSON)
GET    /orders/{order_id}/report.csv the same report as a CSV download
"""

from typing import Optional

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.db.session_manager import get_db
from app.production import service
from app.production.schemas import ProductionOrderCreate, ProductionOrderUpdate

from .common import (
    CurrentUser,
    get_current_active_user,
    handle_domain_errors,
    require_production_read,
    require_production_write,
)

router = APIRouter(prefix="/orders", tags=["Production · Orders"])


@router.get("", summary="List production orders",
            dependencies=[Depends(require_production_read)])
@handle_domain_errors
async def list_orders(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    client_id: Optional[str] = Query(None, description="Only orders of this client"),
    status_id: Optional[int] = Query(None, description="Only orders in this status"),
    search: Optional[str] = Query(None, description="Case-insensitive name filter"),
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    return service.list_orders_page(
        db, skip=skip, limit=limit, client_id=client_id,
        status_id=status_id, search=search,
    )


@router.post("", status_code=status.HTTP_201_CREATED,
             summary="Open a production order (win a project)",
             dependencies=[Depends(require_production_write)])
@handle_domain_errors
async def create_order(
    payload: ProductionOrderCreate,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    """
    Step 1 + 2 of the flow: the company won a project and captures everything
    needed to run it. ``steps`` may be plain names or full step objects, and a
    step may declare ``depends_on_task_ids`` (indices into ``steps`` or ids).
    """
    result = service.create_order(db, payload)
    service.log_event(db, result["project_id"], "order_created_by",
                      f"Created by user {current_user.username}.",
                      user_id=current_user.user_id)
    return result


@router.get("/{order_id}", summary="Get a production order with its steps",
            dependencies=[Depends(require_production_read)])
@handle_domain_errors
async def get_order(
    order_id: str,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    return service.get_order(db, order_id)


@router.patch("/{order_id}", summary="Update a production order",
              dependencies=[Depends(require_production_write)])
@handle_domain_errors
async def update_order(
    order_id: str,
    payload: ProductionOrderUpdate,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    return service.update_order(db, order_id, payload)


@router.delete("/{order_id}", summary="Delete a production order and its steps",
               dependencies=[Depends(require_production_write)])
@handle_domain_errors
async def delete_order(
    order_id: str,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    return service.delete_order(db, order_id)


@router.get("/{order_id}/summary", summary="Dashboard summary of an order",
            dependencies=[Depends(require_production_read)])
@handle_domain_errors
async def get_order_summary(
    order_id: str,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    """
    Counts, derived progress, overdue and blocked steps, and the next step to
    work on — everything a production dashboard needs in one call.
    """
    return service.get_order_summary(db, order_id)


@router.get("/{order_id}/timeline", summary="Steps in execution order",
            dependencies=[Depends(require_production_read)])
@handle_domain_errors
async def get_order_timeline(
    order_id: str,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    return service.get_order_timeline(db, order_id)


@router.get("/{order_id}/events", summary="Audit trail of an order",
            dependencies=[Depends(require_production_read)])
@handle_domain_errors
async def list_order_events(
    order_id: str,
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    return {"project_id": order_id, "events": service.list_events(db, order_id, limit)}


@router.get("/{order_id}/report", summary="Full production report of an order",
            dependencies=[Depends(require_production_read)])
@handle_domain_errors
async def get_order_report(
    order_id: str,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    """
    The production report of one order: header, derived progress, every step
    with its overdue/blocked flags, the dependency edges and the milestones.

    This is the payload a producer exports to hand to a customer or to file
    internally; ``/report.csv`` renders the same data as a spreadsheet.
    """
    return service.build_order_report(db, order_id)


@router.get("/{order_id}/report.csv", summary="Production report as CSV",
            response_class=Response,
            dependencies=[Depends(require_production_read)])
@handle_domain_errors
async def get_order_report_csv(
    order_id: str,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    """
    The same report as a downloadable CSV file.

    The filename is derived from the order id so two exports never overwrite
    each other in a downloads folder.
    """
    report = service.build_order_report(db, order_id)
    csv_body = service.order_report_to_csv(report)
    return Response(
        content=csv_body,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="production-report-{order_id}.csv"',
        },
    )
