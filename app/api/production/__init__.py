"""
HTTP layer of the production module.

Structure
---------
The router is split by resource so each file stays small and the URL space is
obvious at a glance:

    router.py       assembles the sub-routers, owns the error translation
    orders.py       /orders            (a won project)
    steps.py        /orders/{id}/steps (production steps)
    dependencies.py /orders/{id}/steps/{id}/dependencies
    milestones.py   /orders/{id}/milestones
    kpis.py         /orders/{id}/kpis
    statuses.py     /statuses          (reference data)
    legacy.py       deprecated flat routes kept for existing clients

Naming convention
-----------------
Every route is nested under the order it belongs to, so a step is never
addressed without its order:

    GET    /api/production/orders
    POST   /api/production/orders
    GET    /api/production/orders/{order_id}
    PATCH  /api/production/orders/{order_id}
    DELETE /api/production/orders/{order_id}
    GET    /api/production/orders/{order_id}/summary
    GET    /api/production/orders/{order_id}/timeline
    GET    /api/production/orders/{order_id}/events
    GET    /api/production/orders/{order_id}/steps
    POST   /api/production/orders/{order_id}/steps
    PATCH  /api/production/orders/{order_id}/steps/{step_id}
    DELETE /api/production/orders/{order_id}/steps/{step_id}
    GET    /api/production/orders/{order_id}/steps/{step_id}/dependencies
    POST   /api/production/orders/{order_id}/steps/{step_id}/dependencies
    DELETE /api/production/orders/{order_id}/steps/{step_id}/dependencies/{depends_on_id}
    GET    /api/production/orders/{order_id}/milestones
    POST   /api/production/orders/{order_id}/milestones
    PATCH  /api/production/orders/{order_id}/milestones/{milestone_id}
    DELETE /api/production/orders/{order_id}/milestones/{milestone_id}
    GET    /api/production/orders/{order_id}/kpis
    POST   /api/production/orders/{order_id}/kpis
    PATCH  /api/production/orders/{order_id}/kpis/{kpi_id}
    DELETE /api/production/orders/{order_id}/kpis/{kpi_id}
    GET    /api/production/statuses

Backwards compatibility
-----------------------
The first version of this API exposed flat routes (``PATCH /steps/{task_id}``,
``DELETE /steps/{task_id}``). They are kept as deprecated aliases in
``legacy.py`` so an existing client keeps working, but every new caller should
use the nested form, which also validates that the step belongs to the order.
"""

from .router import router

__all__ = ["router"]
