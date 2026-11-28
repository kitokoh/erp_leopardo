"""
Shared HTTP plumbing for the production routers.

Three things live here so no route file repeats them:

* ``handle_domain_errors`` — turns a ``ProductionError`` into the HTTP response
  its class declares, so the service layer never imports FastAPI.
* ``CurrentUser`` — the authenticated-user dependency, aliased once.
* ``require_production_write`` / ``require_production_read`` — the role gates.
  Every production route declares one of them, so a new route cannot ship
  without a permission decision.
"""

from __future__ import annotations

import logging
from typing import Callable, TypeVar

from fastapi import Depends, HTTPException, status

from app.api.auth import get_current_active_user
from app.api.models import UserInDB
from app.production.errors import ProductionError
from app.security.access import module_access_gate

logger = logging.getLogger(__name__)

# The authenticated user, as a dependency alias.
CurrentUser = UserInDB

F = TypeVar("F", bound=Callable)


def to_http_error(exc: ProductionError) -> HTTPException:
    """Maps a domain error to the HTTPException the API should raise."""
    return HTTPException(status_code=exc.status_code, detail=exc.to_dict())


def handle_domain_errors(func: F) -> F:
    """
    Decorator that translates ``ProductionError`` into ``HTTPException``.

    Applied to every route so a domain failure answers with its declared status
    (404 for a missing order, 409 for a cycle, 422 for a broken rule) instead of
    surfacing as an unhandled 500.
    """
    import functools

    @functools.wraps(func)
    async def wrapper(*args, **kwargs):
        try:
            return await func(*args, **kwargs)
        except ProductionError as exc:
            logger.info("Production domain error on %s: %s", func.__name__, exc.detail)
            raise to_http_error(exc) from exc

    return wrapper  # type: ignore[return-value]


# The gates are built from the shared policy declared in
# app.security.policies, so production, clients, products, assets and invoices
# all enforce the same mechanism. The names and the error codes are kept
# identical to the previous hand-written gates: they are part of the module's
# public contract and its tests assert on them.
require_production_read = module_access_gate("production", "read")
require_production_write = module_access_gate("production", "write")


__all__ = [
    "CurrentUser",
    "get_current_active_user",
    "handle_domain_errors",
    "to_http_error",
    "require_production_read",
    "require_production_write",
]
