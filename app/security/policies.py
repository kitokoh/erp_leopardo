"""
Declared access policies of the business modules — pure Python, no FastAPI.

Kept separate from ``app.security.access`` so the domain layer (for example
``app.production.permissions``) can read the policy without importing FastAPI.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, FrozenSet, Optional

from app.services.auth.roles import (
    ADMINISTRATOR,
    ALL_ROLES,
    OPERATOR,
    READ_ONLY_USER,
    STANDARD_USER,
    SUPER_ADMIN,
)

# Roles that may read any business module.
READ_ROLES: FrozenSet[str] = frozenset(
    {ADMINISTRATOR, SUPER_ADMIN, OPERATOR, STANDARD_USER, READ_ONLY_USER}
)

# Roles that may create / modify / delete operational data.
WRITE_ROLES: FrozenSet[str] = frozenset({ADMINISTRATOR, SUPER_ADMIN, OPERATOR})

# Roles that may create / modify / delete accounting documents (invoices).
ACCOUNTING_WRITE_ROLES: FrozenSet[str] = frozenset({ADMINISTRATOR, SUPER_ADMIN})

# Legacy role names mapped to their canonical equivalent.
#
# The role of a user is read from the ``roles`` table (``role.role_name``), so an
# installation seeded before the canonical names existed still carries ``admin``
# or ``hr_manager``. Without this mapping such an installation would be locked
# out of every module — the administrator included. The canonical names stay
# authoritative; the aliases only translate.
LEGACY_ROLE_ALIASES: Dict[str, str] = {
    "admin": ADMINISTRATOR,
    "administrator": ADMINISTRATOR,
    "hr_manager": ADMINISTRATOR,
    "manager": ADMINISTRATOR,
    "user": STANDARD_USER,
    "employee": STANDARD_USER,
    "operator": OPERATOR,
    "readonly": READ_ONLY_USER,
    "read_only": READ_ONLY_USER,
}


def canonical_role(role: Optional[str]) -> Optional[str]:
    """Returns the canonical name of ``role``, translating legacy aliases."""
    if not role:
        return None
    cleaned = role.strip()
    if cleaned in ALL_ROLES:
        return cleaned
    return LEGACY_ROLE_ALIASES.get(cleaned.lower(), cleaned)


@dataclass(frozen=True)
class ModulePolicy:
    """The access policy of one business module."""

    name: str
    read_roles: FrozenSet[str]
    write_roles: FrozenSet[str]

    @property
    def write_roles_label(self) -> str:
        return ", ".join(sorted(self.write_roles))

    def allows_read(self, role: Optional[str]) -> bool:
        return canonical_role(role) in self.read_roles

    def allows_write(self, role: Optional[str]) -> bool:
        return canonical_role(role) in self.write_roles


# Roles that may create / modify / delete HR records (recruitment, employees).
# Hiring decisions are not an atelier operation, so ``Operator`` is excluded.
HR_WRITE_ROLES: FrozenSet[str] = frozenset({ADMINISTRATOR, SUPER_ADMIN})

# Roles that may record money movements (payments, expenses, proformas).
# Same reasoning as invoices: a financial document is not an operational record.
FINANCE_WRITE_ROLES: FrozenSet[str] = ACCOUNTING_WRITE_ROLES

# Roles that may write their OWN performance record (a goal on their own
# employee file, their own review comments).
#
# The performance endpoints already enforce the per-record rule — a caller may
# only touch their own record unless they are Admin/HR (see
# ``check_admin_hr_permission`` and the ``is_own_record`` check in
# ``create_goal_endpoint``). The module gate must therefore let an ordinary
# employee through, otherwise self-service is impossible; ``read_only_user``
# stays out because its name is a promise.
SELF_SERVICE_WRITE_ROLES: FrozenSet[str] = frozenset(
    {ADMINISTRATOR, SUPER_ADMIN, OPERATOR, STANDARD_USER}
)


MODULE_POLICIES: Dict[str, ModulePolicy] = {
    # --- Operational modules: the atelier role writes them. ---
    "production": ModulePolicy("production", READ_ROLES, WRITE_ROLES),
    "clients": ModulePolicy("clients", READ_ROLES, WRITE_ROLES),
    "products": ModulePolicy("products", READ_ROLES, WRITE_ROLES),
    "assets": ModulePolicy("assets", READ_ROLES, WRITE_ROLES),
    "partners": ModulePolicy("partners", READ_ROLES, WRITE_ROLES),
    # --- Accounting documents: only administrators sign them. ---
    "invoices": ModulePolicy("invoices", READ_ROLES, ACCOUNTING_WRITE_ROLES),
    "accounting": ModulePolicy("accounting", READ_ROLES, ACCOUNTING_WRITE_ROLES),
    "payments": ModulePolicy("payments", READ_ROLES, FINANCE_WRITE_ROLES),
    "expenses": ModulePolicy("expenses", READ_ROLES, FINANCE_WRITE_ROLES),
    # A proforma is a commercial offer that becomes an invoice: same gate as
    # the invoice it turns into.
    "proformas": ModulePolicy("proformas", READ_ROLES, FINANCE_WRITE_ROLES),
    # --- HR: hiring and payroll-adjacent data stay with administrators. ---
    "recruitment": ModulePolicy("recruitment", READ_ROLES, HR_WRITE_ROLES),
    # HR reports aggregate other people's data: headcount by department, leave
    # taken, work anniversaries. Reading them is not a self-service act, so the
    # read gate is HR-only — a standard user could otherwise pull the whole
    # company's leave summary. (The tests assert 403 for a regular employee;
    # the policy used to grant READ_ROLES, which made that assertion fail.)
    "hr_reports": ModulePolicy("hr_reports", HR_WRITE_ROLES, HR_WRITE_ROLES),
    # Self-service: the endpoint enforces "own record or Admin/HR".
    "performance": ModulePolicy("performance", READ_ROLES, SELF_SERVICE_WRITE_ROLES),
    # --- Document production: generating a client document is an operational
    # act (the atelier produces the paperwork), but the template library is
    # shared configuration and stays with administrators.
    "documents": ModulePolicy("documents", READ_ROLES, WRITE_ROLES),
    "templates": ModulePolicy("templates", READ_ROLES, ACCOUNTING_WRITE_ROLES),
    # --- Employee files: an employee manages their OWN documents, HR manages
    # everyone's. The module gate must let an ordinary employee through,
    # otherwise self-service is impossible; the endpoint then enforces
    # "own record or Admin/HR" (see ``check_doc_permission``).
    "employee_documents": ModulePolicy(
        "employee_documents", READ_ROLES, SELF_SERVICE_WRITE_ROLES
    ),
    # --- Personal calendar: same self-service shape. The endpoint enforces
    # "own calendar or Admin".
    "calendar": ModulePolicy("calendar", READ_ROLES, SELF_SERVICE_WRITE_ROLES),
    # --- Media library: photographing a delivered project is an operational
    # act, so the atelier role writes it.
    "media": ModulePolicy("media", READ_ROLES, WRITE_ROLES),
    # --- Report configurations are shared configuration: administrators own
    # them, every role may run them.
    "reports": ModulePolicy("reports", READ_ROLES, ACCOUNTING_WRITE_ROLES),
    # --- Application settings drive every module: administrators only.
    "settings": ModulePolicy("settings", READ_ROLES, ACCOUNTING_WRITE_ROLES),
    # --- Employee files. Hiring, editing and deleting an employee record is an
    # HR act, so ``Operator`` is excluded. An employee reading their OWN file is
    # a separate, per-record rule enforced by the endpoint.
    "employees": ModulePolicy("employees", READ_ROLES, HR_WRITE_ROLES),
    # --- Leave. The module gate must let an ordinary employee through, because
    # submitting one's own leave request is self-service; the endpoint then
    # enforces "own request or Admin/HR" for reading and Admin/HR for approving,
    # for the leave types and for the balances.
    "leave": ModulePolicy("leave", READ_ROLES, SELF_SERVICE_WRITE_ROLES),
    # --- Document notes (default per document type + per order document).
    # Writing a note changes what every generated document says, so it is an
    # operational act of the atelier, not a personal one.
    "notes": ModulePolicy("notes", READ_ROLES, WRITE_ROLES),
    # --- Internal stock: the atelier consumes and replenishes it.
    "internal_stock": ModulePolicy("internal_stock", READ_ROLES, WRITE_ROLES),
    # --- Referents are clients acting as commercial references: operational.
    "referents": ModulePolicy("referents", READ_ROLES, WRITE_ROLES),
    # --- Experience records (portfolio / past projects): operational.
    "experience": ModulePolicy("experience", READ_ROLES, WRITE_ROLES),
    # --- Transporters are logistics partners: operational.
    "transporters": ModulePolicy("transporters", READ_ROLES, WRITE_ROLES),
}


def get_policy(module: str) -> ModulePolicy:
    """Returns the policy of ``module``, or raises for an undeclared module."""
    try:
        return MODULE_POLICIES[module]
    except KeyError:  # pragma: no cover - programming error, not a runtime case
        raise ValueError(
            f"No access policy declared for module '{module}'. "
            f"Declared modules: {', '.join(sorted(MODULE_POLICIES))}."
        ) from None


def can_read_module(module: str, role: Optional[str]) -> bool:
    return get_policy(module).allows_read(role)


def can_write_module(module: str, role: Optional[str]) -> bool:
    return get_policy(module).allows_write(role)


__all__ = [
    "READ_ROLES",
    "WRITE_ROLES",
    "ACCOUNTING_WRITE_ROLES",
    "HR_WRITE_ROLES",
    "FINANCE_WRITE_ROLES",
    "SELF_SERVICE_WRITE_ROLES",
    "LEGACY_ROLE_ALIASES",
    "ModulePolicy",
    "MODULE_POLICIES",
    "canonical_role",
    "get_policy",
    "can_read_module",
    "can_write_module",
]
