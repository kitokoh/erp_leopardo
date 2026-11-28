"""
Domain exceptions for the production module.

Each exception carries the HTTP status the API layer should answer with, so the
router never has to guess: it catches ``ProductionError`` and returns
``exc.status_code`` / ``exc.detail``. Keeping the mapping here means the same
rule applies whether the caller is the HTTP API, a CLI script or a test.
"""

from typing import Any, Optional


class ProductionError(Exception):
    """Base class for every production-domain failure."""

    status_code: int = 400
    code: str = "production_error"

    def __init__(self, detail: str, *, code: Optional[str] = None,
                 context: Optional[dict[str, Any]] = None):
        super().__init__(detail)
        self.detail = detail
        if code:
            self.code = code
        self.context = context or {}

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "detail": self.detail}
        if self.context:
            payload["context"] = self.context
        return payload


class ValidationFailed(ProductionError):
    """The payload is syntactically valid but breaks a business rule."""

    status_code = 422
    code = "validation_failed"


class Conflict(ProductionError):
    """The request collides with the current state (duplicate, cycle, ...)."""

    status_code = 409
    code = "conflict"


class OrderNotFound(ProductionError):
    """No production order (row of ``projects``) with that id."""

    status_code = 404
    code = "order_not_found"


class StepNotFound(ProductionError):
    """No production step (row of ``tasks``) with that id."""

    status_code = 404
    code = "step_not_found"


class MilestoneNotFound(ProductionError):
    """No milestone with that id."""

    status_code = 404
    code = "milestone_not_found"


class KpiNotFound(ProductionError):
    """No project KPI with that id."""

    status_code = 404
    code = "kpi_not_found"


__all__ = [
    "ProductionError",
    "ValidationFailed",
    "Conflict",
    "OrderNotFound",
    "StepNotFound",
    "MilestoneNotFound",
    "KpiNotFound",
]
