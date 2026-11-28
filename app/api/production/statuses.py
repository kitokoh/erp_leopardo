"""
Reference data for the production screens.

Route
-----
GET /statuses?status_type=Project|Task

The production dropdowns need the statuses of orders ('Project') and of steps
('Task'). Without them a newly created order has no valid status_id and the
screens cannot render it.
"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db.session_manager import get_db
from app.production import service

from .common import (
    CurrentUser,
    get_current_active_user,
    handle_domain_errors,
    require_production_read,
)

router = APIRouter(prefix="/statuses", tags=["Production · Reference"])


@router.get("", summary="List statuses usable for production orders / steps",
            dependencies=[Depends(require_production_read)])
@handle_domain_errors
async def list_statuses(
    status_type: str = Query("Project", description="'Project' for orders, 'Task' for steps"),
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    return {"status_type": status_type,
            "statuses": service.list_statuses(db, status_type)}
