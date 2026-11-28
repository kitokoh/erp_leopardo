"""
Role-based access control for the production module.

Why a dedicated module
----------------------
The production flow is the one place where a B2B producer account *writes* the
company's operational data: winning a project, capturing the steps, moving them
forward. Until now every production route only required an authenticated user,
so a read-only account could create, modify and delete production orders.

The rules are declared once, in ``app.security.policies``, and consumed by the
routers through the ``require_*`` dependencies. This module re-exports the
production policy under the names the production code and its tests already use,
so there is a single source of truth and no drift between modules.

Policy
------
* **Read** (list/get orders, steps, dependencies, milestones, KPIs, statuses,
  summary, timeline, events, export) — any authenticated user. Reading the
  production state is not sensitive: the desktop GUI shows it to every operator.
* **Write** (create/update/delete an order, its steps, its dependencies, its
  milestones and its KPIs) — ``Administrator``, ``super_admin`` or ``Operator``.
  ``Operator`` is the shop-floor role: it must be able to run production.
  ``standard_user`` and ``read_only_user`` are refused with a 403.

The role names come from ``app.services.auth.roles`` so the policy cannot drift
from the roles the rest of the application seeds.
"""

from __future__ import annotations

from typing import FrozenSet

from app.security.policies import (
    can_read_module,
    can_write_module,
    get_policy,
)

_POLICY = get_policy("production")

# Roles allowed to mutate production data.
PRODUCTION_WRITE_ROLES: FrozenSet[str] = _POLICY.write_roles

# Roles that may only read. Declared explicitly (rather than "everyone else")
# so an unknown role is refused instead of silently granted.
PRODUCTION_READ_ROLES: FrozenSet[str] = _POLICY.read_roles

# Human-readable summary, reused by the 403 message and by the report.
PRODUCTION_WRITE_ROLES_LABEL = _POLICY.write_roles_label


def can_write_production(role: str | None) -> bool:
    """True when ``role`` may create, modify or delete production data."""
    return can_write_module("production", role)


def can_read_production(role: str | None) -> bool:
    """True when ``role`` may read production data."""
    return can_read_module("production", role)


__all__ = [
    "PRODUCTION_WRITE_ROLES",
    "PRODUCTION_READ_ROLES",
    "PRODUCTION_WRITE_ROLES_LABEL",
    "can_write_production",
    "can_read_production",
]
