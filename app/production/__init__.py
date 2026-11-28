"""
Production management domain package.

Business context
----------------
The platform is B2B. A company account can be a reseller (grossiste) OR a
producer that manufactures in-house. When the account declares that it produces
itself and asks for production-management tools, the flow that must be covered
end to end is:

    1. Win / take on a project  -> a *production order*.
    2. Capture everything needed to run it (client, manager, dates, budget,
       priority, status, ordered production steps, step dependencies).
    3. Manage the project from the platform (progress, status, steps,
       dependencies, milestones, KPIs, audit trail).

Layering
--------
This package holds the *domain* layer and knows nothing about HTTP:

    errors.py    domain exceptions carrying the HTTP status they map to
    schemas.py   Pydantic request/response models (validation rules)
    service.py   business rules: validation, progress, dependency graph,
                 audit trail, and the CRUD orchestration

The HTTP layer lives in ``app/api/production/`` and only translates requests
into service calls and domain errors into HTTP responses.

Data model
----------
* A production order IS a row in ``projects`` (app/models/db/projects/project.py).
* Its production steps ARE rows in ``tasks`` linked by ``project_id``
  (app/models/db/misc/tasks.py).
* Step execution order is modelled by ``task_dependencies``
  (app/models/db/misc/task_dependency.py).
* Milestones live in ``milestones`` and KPIs in ``kp_is``.

There is no separate "production order" table; the desktop GUI
(app/project_management/**) uses the same tables, so both surfaces stay
consistent.
"""

from .errors import (
    ProductionError,
    OrderNotFound,
    StepNotFound,
    MilestoneNotFound,
    KpiNotFound,
    ValidationFailed,
    Conflict,
)
from . import schemas, service

__all__ = [
    "ProductionError",
    "OrderNotFound",
    "StepNotFound",
    "MilestoneNotFound",
    "KpiNotFound",
    "ValidationFailed",
    "Conflict",
    "schemas",
    "service",
]
