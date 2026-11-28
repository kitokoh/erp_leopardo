"""
Assembles the production router.

The public entry point is ``app.api.production.router``; ``app/api/main.py``
includes it once. Keeping the assembly here means adding a resource is a
one-line change and the URL prefix is declared in exactly one place.
"""

from fastapi import APIRouter

from . import dependencies, kpis, legacy, milestones, orders, statuses, steps

router = APIRouter(
    prefix="/api/production",
    responses={404: {"description": "Not found"}},
)

# Order matters only for readability: FastAPI matches on the full path, and the
# nested routers all share the /orders/{order_id} prefix without colliding.
router.include_router(orders.router)
router.include_router(steps.router)
router.include_router(dependencies.router)
router.include_router(milestones.router)
router.include_router(kpis.router)
router.include_router(statuses.router)
router.include_router(legacy.router)

__all__ = ["router"]
