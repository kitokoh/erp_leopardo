"""
FastAPI dependencies that enforce the module access policies.

The policies themselves live in ``app.security.policies`` (pure Python, no
FastAPI) so the domain layer can read them. This module only turns a policy
into a dependency:

    @router.post("", dependencies=[Depends(require_module_write("products"))])

Every protected route declares one of the two gates, so a new route cannot ship
without a permission decision.
"""

from __future__ import annotations

from typing import Callable

from fastapi import Depends, HTTPException, status

from app.api.auth import get_current_active_user
from app.api.models import UserInDB

from .policies import (
    ACCOUNTING_WRITE_ROLES,
    FINANCE_WRITE_ROLES,
    HR_WRITE_ROLES,
    MODULE_POLICIES,
    READ_ROLES,
    WRITE_ROLES,
    ModulePolicy,
    can_read_module,
    can_write_module,
    get_policy,
)


def _forbidden(module: str, action: str, role: str | None, policy: ModulePolicy) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={
            "code": f"{module}_{action}_forbidden",
            "detail": (
                f"Role '{role}' may not {action} {module} data. "
                f"Allowed roles: {policy.write_roles_label}."
            ),
        },
    )


def module_access_gate(module: str, action: str) -> Callable:
    """
    Builds the dependency that enforces ``action`` ('read' or 'write') on
    ``module``.

    Returned as a named function so FastAPI's OpenAPI output and the test
    overrides can identify it.
    """
    policy = get_policy(module)
    if action not in ("read", "write"):
        raise ValueError(f"Unknown access action '{action}' (expected 'read' or 'write').")

    async def _gate(current_user: UserInDB = Depends(get_current_active_user)) -> UserInDB:
        allowed = (
            policy.allows_read(current_user.role)
            if action == "read"
            else policy.allows_write(current_user.role)
        )
        if not allowed:
            raise _forbidden(module, action, current_user.role, policy)
        return current_user

    _gate.__name__ = f"require_{module}_{action}"
    _gate.__doc__ = f"Requires the '{action}' permission on the {module} module."
    return _gate


def require_module_read(module: str) -> Callable:
    """Dependency: the caller may read ``module``."""
    return module_access_gate(module, "read")


def require_module_write(module: str) -> Callable:
    """Dependency: the caller may mutate ``module``."""
    return module_access_gate(module, "write")


__all__ = [
    "READ_ROLES",
    "WRITE_ROLES",
    "ACCOUNTING_WRITE_ROLES",
    "HR_WRITE_ROLES",
    "FINANCE_WRITE_ROLES",
    "ModulePolicy",
    "MODULE_POLICIES",
    "get_policy",
    "can_read_module",
    "can_write_module",
    "module_access_gate",
    "require_module_read",
    "require_module_write",
]
