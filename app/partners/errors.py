"""
Domain errors of the partner module.

Same shape as ``app.clients.errors`` and ``app.production.errors``: each error
carries the HTTP status it maps to, so the service layer never imports FastAPI
and the router only translates.
"""

from __future__ import annotations

from typing import Any, Dict, Optional


class PartnerError(Exception):
    """Base class of every partner-domain failure."""

    status_code: int = 400
    code: str = "partner_error"

    def __init__(
        self,
        detail: str,
        *,
        code: Optional[str] = None,
        status_code: Optional[int] = None,
        context: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(detail)
        self.detail = detail
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code
        self.context = context or {}

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"code": self.code, "detail": self.detail}
        if self.context:
            payload["context"] = self.context
        return payload


class PartnerNotFound(PartnerError):
    status_code = 404
    code = "partner_not_found"


class PartnerValidationFailed(PartnerError):
    status_code = 422
    code = "partner_validation_failed"


class PartnerConflict(PartnerError):
    status_code = 409
    code = "partner_conflict"


__all__ = [
    "PartnerError",
    "PartnerNotFound",
    "PartnerValidationFailed",
    "PartnerConflict",
]
