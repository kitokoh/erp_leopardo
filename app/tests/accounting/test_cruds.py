"""
CRUD tests of the accounting module, run against a real Alembic-migrated database.

Why they were rewritten
-----------------------
The previous version built its own schema with
``MainBase.metadata.create_all(bind=engine)`` on an in-memory engine. That
proved nothing about the real database: the accounting tables are created by
migration ``e1f4a6b8c2d3``, and a ``create_all`` schema can silently differ from
it (column names, nullability, defaults). A test that passes on a schema nobody
ships is worse than no test.

The fixture below runs ``alembic upgrade head`` on a throwaway SQLite file and
hands the CRUD layer a session bound to it, so every assertion is made against
the schema the application actually uses.

Run with:
    API_SECRET_KEY=test .venv/bin/python -m pytest app/tests/accounting/test_cruds.py -q
"""

import os
import subprocess
import sys
from datetime import date
from decimal import Decimal

import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    """A session bound to a database migrated to head."""
    db_path = str(tmp_path_factory.mktemp("accountingcruds") / "test.db")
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

    session = session_manager.get_session()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def clean_db(db):
    """
    Empties the accounting tables before each test.

    Deletion order follows the foreign keys: items reference entries, entries
    reference fiscal years, accounts reference their parent.
    """
    from app.accounting import models as acc_models

    for model in (
        acc_models.JournalItem,
        acc_models.JournalEntry,
        acc_models.FinancialStatement,
        acc_models.ChartOfAccounts,
        acc_models.TaxRate,
        acc_models.Currency,
        acc_models.FiscalYear,
    ):
        db.query(model).delete()
    db.commit()
    return db


def _basic_data(db):
    """One fiscal year and the three accounts the journal tests need."""
    from app.accounting import cruds as acc_cruds
    from app.accounting import models as acc_models

    fiscal_year = acc_cruds.fiscal_year.create(
        db,
        obj_in=acc_models.FiscalYearCreate(
            name="FY_JournalTest", start_date=date(2023, 1, 1), end_date=date(2023, 12, 31)
        ),
    )
    cash = acc_cruds.chart_of_accounts.create(
        db,
        obj_in=acc_models.ChartOfAccountsCreate(
            code="1010", name="Cash", account_type=acc_models.AccountTypeEnum.ASSET
        ),
    )
    revenue = acc_cruds.chart_of_accounts.create(
        db,
        obj_in=acc_models.ChartOfAccountsCreate(
            code="4010", name="Sales Revenue", account_type=acc_models.AccountTypeEnum.REVENUE
        ),
    )
    expense = acc_cruds.chart_of_accounts.create(
        db,
        obj_in=acc_models.ChartOfAccountsCreate(
            code="5010", name="Office Expense", account_type=acc_models.AccountTypeEnum.EXPENSE
        ),
    )
    return {"fy": fiscal_year, "cash": cash, "revenue": revenue, "expense": expense}


# --------------------------------------------------------------------------- #
# Fiscal years
# --------------------------------------------------------------------------- #

def test_create_fiscal_year(clean_db):
    from app.accounting import cruds as acc_cruds
    from app.accounting import models as acc_models

    fiscal_year = acc_cruds.fiscal_year.create(
        clean_db,
        obj_in=acc_models.FiscalYearCreate(
            name="FY2023", start_date=date(2023, 1, 1), end_date=date(2023, 12, 31)
        ),
    )
    assert fiscal_year is not None
    assert fiscal_year.name == "FY2023"
    assert fiscal_year.start_date == date(2023, 1, 1)
    assert fiscal_year.status == acc_models.FiscalYearStatusEnum.OPEN


def test_get_fiscal_year(clean_db):
    from app.accounting import cruds as acc_cruds
    from app.accounting import models as acc_models

    created = acc_cruds.fiscal_year.create(
        clean_db,
        obj_in=acc_models.FiscalYearCreate(
            name="FY2024", start_date=date(2024, 1, 1), end_date=date(2024, 12, 31)
        ),
    )
    retrieved = acc_cruds.fiscal_year.get(clean_db, id=created.id)
    assert retrieved is not None
    assert retrieved.id == created.id
    assert retrieved.name == "FY2024"


def test_get_fiscal_year_by_name(clean_db):
    from app.accounting import cruds as acc_cruds
    from app.accounting import models as acc_models

    acc_cruds.fiscal_year.create(
        clean_db,
        obj_in=acc_models.FiscalYearCreate(
            name="FY2025_Test", start_date=date(2025, 1, 1), end_date=date(2025, 12, 31)
        ),
    )
    retrieved = acc_cruds.fiscal_year.get_by_name(clean_db, name="FY2025_Test")
    assert retrieved is not None
    assert retrieved.name == "FY2025_Test"


def test_get_fiscal_year_by_date(clean_db):
    from app.accounting import cruds as acc_cruds
    from app.accounting import models as acc_models

    acc_cruds.fiscal_year.create(
        clean_db,
        obj_in=acc_models.FiscalYearCreate(
            name="FY_DateTest", start_date=date(2023, 6, 1), end_date=date(2024, 5, 31)
        ),
    )
    target = date(2023, 10, 15)
    retrieved = acc_cruds.fiscal_year.get_by_date(clean_db, target_date=target)
    assert retrieved is not None
    assert retrieved.name == "FY_DateTest"
    assert retrieved.start_date <= target <= retrieved.end_date


def test_update_fiscal_year(clean_db):
    from app.accounting import cruds as acc_cruds
    from app.accounting import models as acc_models

    created = acc_cruds.fiscal_year.create(
        clean_db,
        obj_in=acc_models.FiscalYearCreate(
            name="FY_Update", start_date=date(2023, 1, 1), end_date=date(2023, 12, 31)
        ),
    )
    updated = acc_cruds.fiscal_year.update(
        clean_db,
        db_obj=created,
        obj_in=acc_models.FiscalYearUpdate(
            status=acc_models.FiscalYearStatusEnum.CLOSED, is_closed_for_accounting=True
        ),
    )
    assert updated.status == acc_models.FiscalYearStatusEnum.CLOSED
    assert updated.is_closed_for_accounting is True
    assert updated.name == "FY_Update"


# --------------------------------------------------------------------------- #
# Currencies
# --------------------------------------------------------------------------- #

def test_create_currency(clean_db):
    from app.accounting import cruds as acc_cruds
    from app.accounting import models as acc_models

    currency = acc_cruds.currency.create(
        clean_db,
        obj_in=acc_models.CurrencyCreate(
            code="EUR", name="Euro", symbol="€", exchange_rate_to_base=Decimal("0.92")
        ),
    )
    assert currency is not None
    assert currency.code == "EUR"
    assert currency.name == "Euro"


def test_get_currency(clean_db):
    from app.accounting import cruds as acc_cruds
    from app.accounting import models as acc_models

    acc_cruds.currency.create(
        clean_db, obj_in=acc_models.CurrencyCreate(code="GBP", name="British Pound", symbol="£")
    )
    retrieved = acc_cruds.currency.get(clean_db, id="GBP")
    assert retrieved is not None
    assert retrieved.code == "GBP"


def test_set_base_currency(clean_db):
    from app.accounting import cruds as acc_cruds
    from app.accounting import models as acc_models

    acc_cruds.currency.create(
        clean_db,
        obj_in=acc_models.CurrencyCreate(code="USD", name="US Dollar", is_base_currency=False),
    )
    acc_cruds.currency.create(
        clean_db,
        obj_in=acc_models.CurrencyCreate(code="CAD", name="Canadian Dollar", is_base_currency=False),
    )

    acc_cruds.currency.set_base_currency(clean_db, currency_code="CAD")
    base = acc_cruds.currency.get_base_currency(clean_db)
    assert base is not None
    assert base.code == "CAD"

    usd = acc_cruds.currency.get(clean_db, id="USD")
    assert usd is not None
    assert usd.is_base_currency is False


# --------------------------------------------------------------------------- #
# Tax rates and chart of accounts
# --------------------------------------------------------------------------- #

def test_create_tax_rate(clean_db):
    from app.accounting import cruds as acc_cruds
    from app.accounting import models as acc_models

    tax = acc_cruds.tax_rate.create(
        clean_db,
        obj_in=acc_models.TaxRateCreate(
            name="VAT 20%", rate_percentage=Decimal("20.00"), tax_type=acc_models.TaxTypeEnum.VAT
        ),
    )
    assert tax is not None
    assert tax.name == "VAT 20%"
    assert tax.rate_percentage == Decimal("20.00")


def test_create_chart_of_account(clean_db):
    from app.accounting import cruds as acc_cruds
    from app.accounting import models as acc_models

    account = acc_cruds.chart_of_accounts.create(
        clean_db,
        obj_in=acc_models.ChartOfAccountsCreate(
            code="10100", name="Cash", account_type=acc_models.AccountTypeEnum.ASSET
        ),
    )
    assert account is not None
    assert account.code == "10100"
    assert account.name == "Cash"


def test_create_child_account(clean_db):
    from app.accounting import cruds as acc_cruds
    from app.accounting import models as acc_models

    parent = acc_cruds.chart_of_accounts.create(
        clean_db,
        obj_in=acc_models.ChartOfAccountsCreate(
            code="10000", name="Assets", account_type=acc_models.AccountTypeEnum.ASSET
        ),
    )
    child = acc_cruds.chart_of_accounts.create(
        clean_db,
        obj_in=acc_models.ChartOfAccountsCreate(
            code="10100", name="Cash", account_type=acc_models.AccountTypeEnum.ASSET,
            parent_id=parent.id,
        ),
    )
    assert child is not None
    assert child.parent_id == parent.id

    reloaded_parent = (
        clean_db.query(acc_models.ChartOfAccounts)
        .filter(acc_models.ChartOfAccounts.id == parent.id)
        .one()
    )
    assert child in reloaded_parent.children


# --------------------------------------------------------------------------- #
# Journal entries
# --------------------------------------------------------------------------- #

def test_create_journal_entry_with_items_balanced(clean_db):
    from app.accounting import cruds as acc_cruds
    from app.accounting import models as acc_models

    data = _basic_data(clean_db)
    entry = acc_cruds.journal_entry.create_with_items(
        clean_db,
        obj_in=acc_models.JournalEntryCreate(
            entry_date=date(2023, 3, 15),
            description="Received payment for services",
            fiscal_year_id=data["fy"].id,
            items=[
                acc_models.JournalItemCreate(
                    account_id=data["cash"].id, debit_amount=Decimal("100.00")
                ),
                acc_models.JournalItemCreate(
                    account_id=data["revenue"].id, credit_amount=Decimal("100.00")
                ),
            ],
        ),
    )
    assert entry is not None
    assert entry.description == "Received payment for services"
    assert len(entry.items) == 2

    cash_item = next(i for i in entry.items if i.account_id == data["cash"].id)
    revenue_item = next(i for i in entry.items if i.account_id == data["revenue"].id)
    assert cash_item.debit_amount == Decimal("100.00")
    assert cash_item.credit_amount == Decimal("0.00")
    assert revenue_item.credit_amount == Decimal("100.00")
    assert revenue_item.debit_amount == Decimal("0.00")


def test_create_journal_entry_unbalanced_raises_error(clean_db):
    """
    An unbalanced entry is refused.

    The rule lives in the ``JournalEntryCreate`` validator, so the payload is
    rejected at construction time — before the CRUD is reached. The CRUD keeps
    its own guard for callers that build the model with ``model_construct``.
    """
    from app.accounting import models as acc_models

    data = _basic_data(clean_db)
    with pytest.raises(ValueError, match="Total debits must equal total credits"):
        acc_models.JournalEntryCreate(
            entry_date=date(2023, 3, 16),
            description="Test unbalanced",
            fiscal_year_id=data["fy"].id,
            items=[
                acc_models.JournalItemCreate(
                    account_id=data["cash"].id, debit_amount=Decimal("100.00")
                ),
                acc_models.JournalItemCreate(
                    account_id=data["revenue"].id, credit_amount=Decimal("90.00")
                ),
            ],
        )


def test_create_journal_entry_item_both_debit_credit_raises_error(clean_db):
    """A single line cannot be both a debit and a credit."""
    from app.accounting import models as acc_models

    data = _basic_data(clean_db)
    with pytest.raises(ValueError, match="Debit and credit amounts cannot both be non-zero"):
        acc_models.JournalItemCreate(
            account_id=data["cash"].id,
            debit_amount=Decimal("100.00"),
            credit_amount=Decimal("50.00"),
        )


def test_get_journal_items_for_account(clean_db):
    from app.accounting import cruds as acc_cruds
    from app.accounting import models as acc_models

    data = _basic_data(clean_db)
    acc_cruds.journal_entry.create_with_items(
        clean_db,
        obj_in=acc_models.JournalEntryCreate(
            entry_date=date(2023, 4, 1), description="Cash Sale 1",
            fiscal_year_id=data["fy"].id,
            items=[
                acc_models.JournalItemCreate(
                    account_id=data["cash"].id, debit_amount=Decimal("200.00")
                ),
                acc_models.JournalItemCreate(
                    account_id=data["revenue"].id, credit_amount=Decimal("200.00")
                ),
            ],
        ),
    )
    acc_cruds.journal_entry.create_with_items(
        clean_db,
        obj_in=acc_models.JournalEntryCreate(
            entry_date=date(2023, 4, 5), description="Office Expense Payment",
            fiscal_year_id=data["fy"].id,
            items=[
                acc_models.JournalItemCreate(
                    account_id=data["expense"].id, debit_amount=Decimal("50.00")
                ),
                acc_models.JournalItemCreate(
                    account_id=data["cash"].id, credit_amount=Decimal("50.00")
                ),
            ],
        ),
    )

    cash_items = acc_cruds.journal_item.get_items_for_account(
        clean_db, account_id=data["cash"].id
    )
    assert len(cash_items) == 2
    assert sum(i.debit_amount for i in cash_items) == Decimal("200.00")
    assert sum(i.credit_amount for i in cash_items) == Decimal("50.00")


# --------------------------------------------------------------------------- #
# Financial statements and trial balance
# --------------------------------------------------------------------------- #

def test_create_financial_statement(clean_db):
    from app.accounting import cruds as acc_cruds
    from app.accounting import models as acc_models

    data = _basic_data(clean_db)
    statement_data = {"balance_sheet_items": [{"account": "Cash", "balance": "1000.00"}]}
    statement = acc_cruds.financial_statement.create(
        clean_db,
        obj_in=acc_models.FinancialStatementCreate(
            name="Balance Sheet Q1 2023",
            statement_type=acc_models.FinancialStatementTypeEnum.BALANCE_SHEET,
            fiscal_year_id=data["fy"].id,
            period_start_date=date(2023, 1, 1),
            period_end_date=date(2023, 3, 31),
            data_json=statement_data,
        ),
    )
    assert statement is not None
    assert statement.name == "Balance Sheet Q1 2023"
    assert statement.data_json == statement_data


def test_get_trial_balance(clean_db):
    from app.accounting import cruds as acc_cruds
    from app.accounting import models as acc_models

    data = _basic_data(clean_db)

    for entry_date, description, debit_account, credit_account, amount in (
        (date(2023, 1, 10), "Sale 1", data["cash"], data["revenue"], "500.00"),
        (date(2023, 1, 15), "Expense 1", data["expense"], data["cash"], "75.00"),
        (date(2023, 1, 20), "Sale 2", data["cash"], data["revenue"], "300.00"),
    ):
        acc_cruds.journal_entry.create_with_items(
            clean_db,
            obj_in=acc_models.JournalEntryCreate(
                entry_date=entry_date, description=description,
                fiscal_year_id=data["fy"].id,
                items=[
                    acc_models.JournalItemCreate(
                        account_id=debit_account.id, debit_amount=Decimal(amount)
                    ),
                    acc_models.JournalItemCreate(
                        account_id=credit_account.id, credit_amount=Decimal(amount)
                    ),
                ],
            ),
        )

    trial_balance = acc_cruds.get_trial_balance(
        clean_db, fiscal_year_id=data["fy"].id, until_date=date(2023, 1, 31)
    )
    assert len(trial_balance) == 3

    assert sum(row["total_debit"] for row in trial_balance) == Decimal("875.00")
    assert sum(row["total_credit"] for row in trial_balance) == Decimal("875.00")

    cash_row = next(r for r in trial_balance if r["account_code"] == data["cash"].code)
    revenue_row = next(r for r in trial_balance if r["account_code"] == data["revenue"].code)
    expense_row = next(r for r in trial_balance if r["account_code"] == data["expense"].code)

    assert cash_row["total_debit"] == Decimal("800.00")
    assert cash_row["total_credit"] == Decimal("75.00")
    assert cash_row["balance"] == Decimal("725.00")

    assert revenue_row["total_debit"] == Decimal("0.00")
    assert revenue_row["total_credit"] == Decimal("800.00")
    assert revenue_row["balance"] == Decimal("800.00")

    assert expense_row["total_debit"] == Decimal("75.00")
    assert expense_row["total_credit"] == Decimal("0.00")
    assert expense_row["balance"] == Decimal("75.00")
