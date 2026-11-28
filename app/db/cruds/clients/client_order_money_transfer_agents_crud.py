"""
CRUD for the money-transfer-agent assignments of a client order.

Rewritten on SQLAlchemy. The previous version was written against a schema that
never existed: it used ``assignment_id`` as the primary key (the real one is
``client_order_money_transfer_agent_id``), and it read/wrote ``agent_id``,
``assignment_details``, ``fee_estimate``, ``assigned_at``, ``email_status`` and
``deleted_at`` — none of which were columns. Every INSERT therefore raised
``no such column``, which the ``except sqlite3.Error`` branch turned into
``{'success': False}``: assigning an agent silently did nothing, and the two
listing functions returned ``[]`` because their SELECT named the same missing
columns.

The public signatures are unchanged (the PyQt5 dialog calls them by keyword),
so the GUI keeps working; only the storage layer changed.
"""

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.session_manager import session_manager
from app.models.db.clients.clientorder_moneytransferagents import (
    ClientOrderMoneyTransferAgent,
)
from app.models.db.misc.moneytransferagents import MoneyTransferAgent
from app.models.db.projects.project import Project

logger = logging.getLogger(__name__)

VALID_EMAIL_STATUSES = ("Pending", "Sent", "Failed", "Not Applicable")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _session(db: Optional[Session]) -> Session:
    """Uses the caller's session when given, otherwise opens a short-lived one."""
    return db if db is not None else session_manager.get_session()


def _owns_session(db: Optional[Session]) -> bool:
    return db is None


def assign_agent_to_client_order(
    client_id: str,
    order_id: str,
    agent_id: str,
    assignment_details: Optional[str] = None,
    fee_estimate: Optional[float] = None,
    db: Optional[Session] = None,
    conn: Optional[Any] = None,  # legacy keyword kept for the GUI call sites
) -> Dict[str, Any]:
    """
    Assigns a money-transfer agent to a client's order.

    Returns ``{'success': True, 'assignment_id': ...}`` or
    ``{'success': False, 'error': ...}`` — the shape the dialog expects.
    """
    if not all([client_id, order_id, agent_id]):
        return {"success": False, "error": "Client ID, Order ID, and Agent ID are required."}

    session = _session(db)
    try:
        now = _utcnow()
        assignment = ClientOrderMoneyTransferAgent(
            client_order_money_transfer_agent_id=str(uuid.uuid4()),
            client_id=client_id,
            order_id=order_id,
            money_transfer_agent_id=agent_id,
            assignment_details=assignment_details,
            fee_estimate=fee_estimate,
            assigned_at=now,
            email_status="Pending",
            created_at=now,
            updated_at=now,
            is_deleted=False,
        )
        session.add(assignment)
        session.commit()
        return {
            "success": True,
            "assignment_id": assignment.client_order_money_transfer_agent_id,
        }
    except IntegrityError as exc:
        session.rollback()
        logger.error(
            "Integrity error assigning agent to client order (%s, %s, %s): %s",
            client_id, order_id, agent_id, exc,
        )
        return {
            "success": False,
            "error": (
                f"Database integrity error: {exc}. "
                "Ensure Client, Order/Project, and Agent exist."
            ),
        }
    except SQLAlchemyError as exc:
        session.rollback()
        logger.error("Database error assigning agent to client order: %s", exc)
        return {"success": False, "error": str(exc)}
    finally:
        if _owns_session(db):
            session.close()


def _assignment_rows(query) -> List[Dict[str, Any]]:
    """Serialises the joined rows into the dicts the GUI reads."""
    rows: List[Dict[str, Any]] = []
    for assignment, agent, project_name in query.all():
        rows.append({
            "assignment_id": assignment.client_order_money_transfer_agent_id,
            "client_order_money_transfer_agent_id": assignment.client_order_money_transfer_agent_id,
            "client_id": assignment.client_id,
            "order_id": assignment.order_id,
            "agent_id": assignment.money_transfer_agent_id,
            "assignment_details": assignment.assignment_details,
            "fee_estimate": assignment.fee_estimate,
            "assigned_at": assignment.assigned_at.isoformat() if assignment.assigned_at else None,
            "updated_at": assignment.updated_at.isoformat() if assignment.updated_at else None,
            "email_status": assignment.email_status,
            "is_deleted": 1 if assignment.is_deleted else 0,
            "deleted_at": assignment.deleted_at.isoformat() if assignment.deleted_at else None,
            "agent_name": agent.name if agent else None,
            "agent_email": agent.email if agent else None,
            "agent_phone": agent.phone_number if agent else None,
            "agent_type": agent.agent_type if agent else None,
            "project_name": project_name,
        })
    return rows


def _base_query(session: Session, include_deleted: bool):
    query = (
        session.query(ClientOrderMoneyTransferAgent, MoneyTransferAgent, Project.project_name)
        .outerjoin(
            MoneyTransferAgent,
            ClientOrderMoneyTransferAgent.money_transfer_agent_id == MoneyTransferAgent.agent_id,
        )
        .outerjoin(Project, ClientOrderMoneyTransferAgent.order_id == Project.project_id)
    )
    if not include_deleted:
        query = query.filter(ClientOrderMoneyTransferAgent.is_deleted.is_(False))
    return query


def get_assigned_agents_for_client_order(
    client_id: str,
    order_id: str,
    db: Optional[Session] = None,
    include_deleted: bool = False,
    conn: Optional[Any] = None,  # legacy keyword kept for the GUI call sites
) -> List[Dict[str, Any]]:
    """Agents assigned to one client order, with agent and project details."""
    if not client_id or not order_id:
        logger.warning("Client ID and Order ID are required for get_assigned_agents_for_client_order.")
        return []

    session = _session(db)
    try:
        query = _base_query(session, include_deleted).filter(
            ClientOrderMoneyTransferAgent.client_id == client_id,
            ClientOrderMoneyTransferAgent.order_id == order_id,
        ).order_by(MoneyTransferAgent.name.asc())
        return _assignment_rows(query)
    except SQLAlchemyError as exc:
        logger.error("Error fetching assigned agents for client order: %s", exc)
        return []
    finally:
        if _owns_session(db):
            session.close()


def get_assigned_agents_for_client(
    client_id: str,
    db: Optional[Session] = None,
    include_deleted: bool = False,
    conn: Optional[Any] = None,  # legacy keyword kept for the GUI call sites
) -> List[Dict[str, Any]]:
    """Every agent assigned to a client, across all its orders."""
    if not client_id:
        logger.warning("Client ID is required for get_assigned_agents_for_client.")
        return []

    session = _session(db)
    try:
        query = _base_query(session, include_deleted).filter(
            ClientOrderMoneyTransferAgent.client_id == client_id,
        ).order_by(Project.project_name.asc(), MoneyTransferAgent.name.asc())
        return _assignment_rows(query)
    except SQLAlchemyError as exc:
        logger.error("Error fetching assigned agents for client '%s': %s", client_id, exc)
        return []
    finally:
        if _owns_session(db):
            session.close()


def update_assignment_details(
    assignment_id: str,
    details: Optional[str] = None,
    fee: Optional[float] = None,
    email_status: Optional[str] = None,
    db: Optional[Session] = None,
    conn: Optional[Any] = None,  # legacy keyword kept for the GUI call sites
) -> Dict[str, Any]:
    """Updates the free-text details, the fee estimate and/or the e-mail status."""
    if not assignment_id:
        return {"success": False, "error": "Assignment ID is required."}

    if email_status is not None and email_status not in VALID_EMAIL_STATUSES:
        return {"success": False, "error": "Invalid email_status value."}

    session = _session(db)
    try:
        assignment = session.get(ClientOrderMoneyTransferAgent, assignment_id)
        if assignment is None:
            return {"success": False, "error": "Assignment not found or no changes made."}

        changed = False
        if details is not None:
            assignment.assignment_details = details
            changed = True
        if fee is not None:
            assignment.fee_estimate = fee
            changed = True
        if email_status is not None:
            assignment.email_status = email_status
            changed = True

        if not changed:
            return {"success": False, "error": "No details provided for update."}

        assignment.updated_at = _utcnow()
        session.commit()
        return {"success": True, "updated_count": 1}
    except SQLAlchemyError as exc:
        session.rollback()
        logger.error("Database error updating assignment %s: %s", assignment_id, exc)
        return {"success": False, "error": str(exc)}
    finally:
        if _owns_session(db):
            session.close()


def unassign_agent_from_client_order(
    assignment_id: str,
    db: Optional[Session] = None,
    conn: Optional[Any] = None,  # legacy keyword kept for the GUI call sites
) -> Dict[str, Any]:
    """Soft-deletes an assignment, so the history stays auditable."""
    if not assignment_id:
        return {"success": False, "error": "Assignment ID is required."}

    session = _session(db)
    try:
        assignment = session.get(ClientOrderMoneyTransferAgent, assignment_id)
        if assignment is None or assignment.is_deleted:
            return {"success": False, "error": "Assignment not found or already deleted."}

        now = _utcnow()
        assignment.is_deleted = True
        assignment.deleted_at = now
        assignment.updated_at = now
        session.commit()
        return {"success": True, "message": "Assignment soft deleted."}
    except SQLAlchemyError as exc:
        session.rollback()
        logger.error("Database error unassigning agent %s: %s", assignment_id, exc)
        return {"success": False, "error": str(exc)}
    finally:
        if _owns_session(db):
            session.close()


__all__ = [
    "assign_agent_to_client_order",
    "get_assigned_agents_for_client_order",
    "get_assigned_agents_for_client",
    "update_assignment_details",
    "unassign_agent_from_client_order",
]
