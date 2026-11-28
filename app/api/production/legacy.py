"""
Deprecated flat routes, kept so existing clients keep working.

The first version of this API addressed steps without their order:

    PATCH  /api/production/steps/{task_id}
    DELETE /api/production/steps/{task_id}

Those routes are still served, but they are marked ``deprecated`` in the OpenAPI
schema and every new caller should use the nested form
(``/orders/{order_id}/steps/{step_id}``), which additionally validates that the
step belongs to the order in the path.

Nothing else is duplicated here: the handlers delegate to the same service
functions, so behaviour cannot drift between the two URL shapes.
"""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db.session_manager import get_db
from app.production import service
from app.production.schemas import ProductionStepUpdate

from .common import (
    CurrentUser,
    get_current_active_user,
    handle_domain_errors,
    require_production_write,
)

router = APIRouter(prefix="/steps", tags=["Production · Legacy (deprecated)"])


@router.patch("/{task_id}", deprecated=True,
              summary="[deprecated] Update a step without its order",
              dependencies=[Depends(require_production_write)])
@handle_domain_errors
async def legacy_update_step(
    task_id: int,
    payload: ProductionStepUpdate,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    """Deprecated: use ``PATCH /orders/{order_id}/steps/{step_id}``."""
    return service.update_step(db, task_id, payload)


@router.delete("/{task_id}", deprecated=True,
               summary="[deprecated] Delete a step without its order",
               dependencies=[Depends(require_production_write)])
@handle_domain_errors
async def legacy_delete_step(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_active_user),
):
    """Deprecated: use ``DELETE /orders/{order_id}/steps/{step_id}``."""
    return service.delete_step(db, task_id)
