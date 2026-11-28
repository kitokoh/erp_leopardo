"""
HTTP integration tests for the accounting module.

These drive the real FastAPI app through ``TestClient`` against a real,
Alembic-migrated SQLite database, with an authenticated user injected through
``dependency_overrides`` — the same pattern as ``app/tests/api/test_clients_api.py``.

Why they were rewritten
-----------------------
The previous version built its own tables with ``MainBase.metadata.create_all``
and called the API **without any token**. That worked only because the
accounting router was never registered (its import was broken), so the requests
hit a 404 and the assertions were never reached. Now that the router is live and
gated, every call needs an authenticated user; the fixture below provides one.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/accounting -q
"""

import os
import subprocess
import sys
import uuid
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))

# Role the authenticated test user currently has. Mutated by the `as_role`
# fixture so the permission tests can impersonate a refused role and then
# restore the default one.
_CURRENT_ROLE = {"value": "Administrator"}


@pytest.fixture()
def as_role():
    """Impersonate a role for the duration of one test, then restore it."""
    previous = _CURRENT_ROLE["value"]

    def _set(role: str) -> None:
        _CURRENT_ROLE["value"] = role

    yield _set
    _CURRENT_ROLE["value"] = previous


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    """A TestClient bound to a freshly migrated database and a seeded user."""
    db_path = str(tmp_path_factory.mktemp("accountingapi") / "test.db")
    env = os.environ.copy()
    env["ALEMBIC_DATABASE_URL"] = f"sqlite:///{db_path}"
    env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=PROJECT_ROOT, env=env, check=True, capture_output=True,
    )

    from app.db.session_manager import session_manager
    session_manager.engine = None
    session_manager.SessionLocal = None
    session_manager.initialize_engine_and_session(db_path)

    from app.models.db.users.user import User
    from app.utils.auth import hash_password

    session = session_manager.get_session()
    try:
        user = User(
            user_id=str(uuid.uuid4()), username="accountingapi", email="accountingapi@test.com",
            hashed_password=hash_password("x"), full_name="Accounting API", is_active=True,
        )
        session.add(user)
        session.commit()
        user_id = user.user_id
    finally:
        session.close()

    from app.api.main import app
    from app.api.auth import get_current_active_user
    from app.api.models import UserInDB
    from app.db.session_manager import get_db as get_db_dependency

    async def _override_user():
        return UserInDB(
            username="accountingapi", email="accountingapi@test.com", full_name="Accounting API",
            role=_CURRENT_ROLE["value"], is_active=True, user_id=user_id,
        )

    def _override_get_db():
        db = session_manager.get_session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_current_active_user] = _override_user
    app.dependency_overrides[get_db_dependency] = _override_get_db

    with TestClient(app) as test_client:
        test_client.user_id = user_id  # type: ignore[attr-defined]
        yield test_client

    app.dependency_overrides.clear()


# --------------------------------------------------------------------------- #
# Fiscal years
# --------------------------------------------------------------------------- #
# The fixture is module-scoped (one Alembic migration for the whole file), so
# every test shares the same database. ``acc_fiscal_years`` has UNIQUE
# constraints on ``name``, ``start_date`` and ``end_date``, so each helper call
# must mint a distinct fiscal year instead of reusing "FY_API_Test".
_FY_COUNTER = {"n": 0}


def _create_fiscal_year(client, name=None):
    _FY_COUNTER["n"] += 1
    n = _FY_COUNTER["n"]
    response = client.post(
        "/accounting/fiscal-years/",
        json={
            "name": name or f"FY_API_Test_{n}",
            "start_date": f"20{10 + n:02d}-01-01",
            "end_date": f"20{10 + n:02d}-12-31",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_create_fiscal_year_api(client):
    response = client.post(
        "/accounting/fiscal-years/",
        json={"name": "FY2023_API", "start_date": "2023-01-01", "end_date": "2023-12-31", "status": "open"},
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["name"] == "FY2023_API"
    assert data["status"] == "open"


def test_read_fiscal_years_api(client):
    created = _create_fiscal_year(client)
    response = client.get("/accounting/fiscal-years/")
    assert response.status_code == 200, response.text
    data = response.json()
    assert isinstance(data, list)
    assert len(data) > 0
    assert any(row["id"] == created["id"] for row in data)


def test_read_single_fiscal_year_api(client):
    created = _create_fiscal_year(client)
    response = client.get(f"/accounting/fiscal-years/{created['id']}")
    assert response.status_code == 200, response.text
    assert response.json()["id"] == created["id"]


def test_update_fiscal_year_api(client):
    created = _create_fiscal_year(client)
    response = client.put(
        f"/accounting/fiscal-years/{created['id']}",
        json={"status": "closed", "is_closed_for_accounting": True},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["status"] == "closed"
    assert data["is_closed_for_accounting"] is True


def test_read_non_existent_fiscal_year_api(client):
    response = client.get("/accounting/fiscal-years/non_existent_uuid")
    assert response.status_code == 404
    assert "Fiscal year not found" in response.json()["detail"]


# --------------------------------------------------------------------------- #
# Currencies / chart of accounts
# --------------------------------------------------------------------------- #
def test_create_currency_api(client):
    response = client.post(
        "/accounting/currencies/", json={"code": "TST", "name": "Test Currency", "symbol": "T"}
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["code"] == "TST"
    assert data["name"] == "Test Currency"


def test_create_chart_of_account_api(client):
    response = client.post(
        "/accounting/chart-of-accounts/",
        json={"code": "9999", "name": "API Test Account", "account_type": "asset"},
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["code"] == "9999"
    assert data["account_type"] == "asset"


def test_create_chart_of_account_with_parent_api(client):
    parent = client.post(
        "/accounting/chart-of-accounts/",
        json={"code": "8000", "name": "API Parent", "account_type": "liability"},
    )
    assert parent.status_code == 201, parent.text
    parent_id = parent.json()["id"]

    child = client.post(
        "/accounting/chart-of-accounts/",
        json={"code": "8001", "name": "API Child", "account_type": "liability", "parent_id": parent_id},
    )
    assert child.status_code == 201, child.text
    assert child.json()["parent_id"] == parent_id

# --------------------------------------------------------------------------- #
# Journal entries
# --------------------------------------------------------------------------- #
def _setup_accounts(client):
    """Creates a fiscal year plus a cash and a revenue account, all unique."""
    _FY_COUNTER["n"] += 1
    n = _FY_COUNTER["n"]
    fy = _create_fiscal_year(client)
    cash = client.post(
        "/accounting/chart-of-accounts/",
        json={"code": f"1010A{n}", "name": f"Cash API {n}", "account_type": "asset"},
    )
    assert cash.status_code == 201, cash.text
    revenue = client.post(
        "/accounting/chart-of-accounts/",
        json={"code": f"4010A{n}", "name": f"Revenue API {n}", "account_type": "revenue"},
    )
    assert revenue.status_code == 201, revenue.text
    return {
        "fiscal_year_id": fy["id"],
        "cash_account_id": cash.json()["id"],
        "revenue_account_id": revenue.json()["id"],
        "cash_code": f"1010A{n}",
        "fy_end_date": fy["end_date"],
        "fy_start_date": fy["start_date"],
    }


def test_create_journal_entry_api_balanced(client):
    ids = _setup_accounts(client)
    response = client.post(
        "/accounting/journal-entries/",
        json={
            "entry_date": "2023-07-01",
            "description": "API Test Entry - Balanced",
            "fiscal_year_id": ids["fiscal_year_id"],
            "items": [
                {"account_id": ids["cash_account_id"], "debit_amount": "150.00", "credit_amount": "0.00"},
                {"account_id": ids["revenue_account_id"], "debit_amount": "0.00", "credit_amount": "150.00"},
            ],
        },
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["description"] == "API Test Entry - Balanced"
    assert len(data["items"]) == 2


def test_create_journal_entry_api_unbalanced(client):
    ids = _setup_accounts(client)
    response = client.post(
        "/accounting/journal-entries/",
        json={
            "entry_date": "2023-07-02",
            "description": "API Test Entry - Unbalanced",
            "fiscal_year_id": ids["fiscal_year_id"],
            "items": [
                {"account_id": ids["cash_account_id"], "debit_amount": "150.00"},
                {"account_id": ids["revenue_account_id"], "credit_amount": "140.00"},
            ],
        },
    )
    # The balance rule is enforced by the Pydantic validator, so FastAPI answers
    # 422 (unprocessable payload) rather than 400. Either way the entry is
    # refused, which is what matters.
    assert response.status_code in (400, 422), response.text
    assert "Total debits must equal total credits" in response.text


def test_create_journal_entry_api_inactive_account(client):
    ids = _setup_accounts(client)
    client.put(f"/accounting/chart-of-accounts/{ids['cash_account_id']}", json={"is_active": False})

    response = client.post(
        "/accounting/journal-entries/",
        json={
            "entry_date": "2023-07-03",
            "description": "API Test Entry - Inactive Account",
            "fiscal_year_id": ids["fiscal_year_id"],
            "items": [
                {"account_id": ids["cash_account_id"], "debit_amount": "50.00"},
                {"account_id": ids["revenue_account_id"], "credit_amount": "50.00"},
            ],
        },
    )
    assert response.status_code == 400, response.text
    assert "is not active" in response.json()["detail"]


def test_get_trial_balance_report_api(client):
    ids = _setup_accounts(client)
    client.post(
        "/accounting/journal-entries/",
        json={
            "entry_date": ids["fy_start_date"], "description": "Report Test Entry",
            "fiscal_year_id": ids["fiscal_year_id"],
            "items": [
                {"account_id": ids["cash_account_id"], "debit_amount": "1000.50"},
                {"account_id": ids["revenue_account_id"], "credit_amount": "1000.50"},
            ],
        },
    )

    response = client.get(
        "/accounting/reports/trial-balance/",
        params={"fiscal_year_id": ids["fiscal_year_id"], "until_date": ids["fy_end_date"]},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert isinstance(data, list) and len(data) > 0

    total_debits = sum(Decimal(str(item.get("total_debit", "0"))) for item in data)
    total_credits = sum(Decimal(str(item.get("total_credit", "0"))) for item in data)
    assert total_debits == total_credits
    assert total_debits == Decimal("1000.50")

    cash_row = next(item for item in data if item["account_code"] == ids["cash_code"])
    assert Decimal(str(cash_row["balance"])) == Decimal("1000.50")


# --------------------------------------------------------------------------- #
# Access gates
# --------------------------------------------------------------------------- #
def test_read_only_role_can_read_accounting(client, as_role):
    as_role("read_only_user")
    response = client.get("/accounting/fiscal-years/")
    assert response.status_code == 200, response.text


def test_operator_cannot_write_accounting(client, as_role):
    """An accounting document is not an atelier record: Operator may not sign it."""
    as_role("Operator")
    response = client.post(
        "/accounting/fiscal-years/",
        json={"name": "FY_OPERATOR", "start_date": "2024-01-01", "end_date": "2024-12-31"},
    )
    assert response.status_code == 403, response.text


def test_unknown_role_is_refused(client, as_role):
    as_role("some_unknown_role")
    response = client.get("/accounting/fiscal-years/")
    assert response.status_code == 403, response.text

