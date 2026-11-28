"""create accounting tables

Revision ID: e1f4a6b8c2d3
Revises: d9b3e5f7a1c2
Create Date: 2026-11-24

Why this migration exists
-------------------------
The accounting module (``app/accounting``) declares eight tables — chart of
accounts, journal entries, journal items, financial statements, tax rates,
currencies, fiscal years — but **no migration ever created them**. The module
was also unreachable from the API (its router import was broken), so the gap
went unnoticed: the tables only ever existed in the throwaway in-memory database
the old unit tests built with ``metadata.create_all``.

Now that the router is registered, the tables must exist in a migrated database
or every accounting endpoint answers 500. This migration creates them, in
dependency order, and is fully reversible.

Table names and columns are taken from ``app/accounting/models.py``; the enum
columns are stored as their **names** (SQLAlchemy's default for ``Enum``), which
is what the ORM reads back.
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "e1f4a6b8c2d3"
down_revision = "d9b3e5f7a1c2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # --- Currencies (no dependency) ---
    op.create_table(
        "acc_currencies",
        sa.Column("code", sa.String(length=3), primary_key=True, nullable=False),
        sa.Column("name", sa.String(), nullable=False, unique=True),
        sa.Column("symbol", sa.String(length=5), nullable=True),
        sa.Column("exchange_rate_to_base", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("is_base_currency", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    # --- Fiscal years (no dependency) ---
    op.create_table(
        "acc_fiscal_years",
        sa.Column("id", sa.String(), primary_key=True, nullable=False),
        sa.Column("name", sa.String(), nullable=False, unique=True),
        sa.Column("start_date", sa.Date(), nullable=False, unique=True),
        sa.Column("end_date", sa.Date(), nullable=False, unique=True),
        sa.Column("status", sa.String(), nullable=False, server_default="OPEN"),
        sa.Column("is_closed_for_accounting", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    # --- Chart of accounts (self-referential parent) ---
    op.create_table(
        "acc_chart_of_accounts",
        sa.Column("id", sa.String(), primary_key=True, nullable=False),
        sa.Column("code", sa.String(), nullable=False, unique=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("account_type", sa.String(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("parent_id", sa.String(), sa.ForeignKey("acc_chart_of_accounts.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_acc_chart_of_accounts_code", "acc_chart_of_accounts", ["code"])
    op.create_index("ix_acc_chart_of_accounts_name", "acc_chart_of_accounts", ["name"])

    # --- Tax rates (no dependency) ---
    op.create_table(
        "acc_tax_rates",
        sa.Column("id", sa.String(), primary_key=True, nullable=False),
        sa.Column("name", sa.String(), nullable=False, unique=True),
        sa.Column("rate_percentage", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.Column("tax_type", sa.String(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    # --- Journal entries (depends on fiscal years) ---
    op.create_table(
        "acc_journal_entries",
        sa.Column("id", sa.String(), primary_key=True, nullable=False),
        sa.Column("entry_date", sa.Date(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("reference_number", sa.String(), nullable=True),
        sa.Column("fiscal_year_id", sa.String(), sa.ForeignKey("acc_fiscal_years.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_acc_journal_entries_entry_date", "acc_journal_entries", ["entry_date"])
    op.create_index("ix_acc_journal_entries_reference_number", "acc_journal_entries", ["reference_number"])

    # --- Journal items (depends on entries and accounts) ---
    op.create_table(
        "acc_journal_items",
        sa.Column("id", sa.String(), primary_key=True, nullable=False),
        sa.Column("journal_entry_id", sa.String(), sa.ForeignKey("acc_journal_entries.id"), nullable=False),
        sa.Column("account_id", sa.String(), sa.ForeignKey("acc_chart_of_accounts.id"), nullable=False),
        sa.Column("debit_amount", sa.Numeric(precision=18, scale=2), nullable=False, server_default="0.00"),
        sa.Column("credit_amount", sa.Numeric(precision=18, scale=2), nullable=False, server_default="0.00"),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint(
            "journal_entry_id", "account_id", "debit_amount", "credit_amount",
            name="uq_journal_item_detail",
        ),
    )
    op.create_index("ix_acc_journal_items_journal_entry_id", "acc_journal_items", ["journal_entry_id"])
    op.create_index("ix_acc_journal_items_account_id", "acc_journal_items", ["account_id"])

    # --- Financial statements (depends on fiscal years) ---
    op.create_table(
        "acc_financial_statements",
        sa.Column("id", sa.String(), primary_key=True, nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("statement_type", sa.String(), nullable=False),
        sa.Column("fiscal_year_id", sa.String(), sa.ForeignKey("acc_fiscal_years.id"), nullable=False),
        sa.Column("period_start_date", sa.Date(), nullable=False),
        sa.Column("period_end_date", sa.Date(), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("data_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    # Reverse dependency order.
    op.drop_table("acc_financial_statements")
    op.drop_index("ix_acc_journal_items_account_id", table_name="acc_journal_items")
    op.drop_index("ix_acc_journal_items_journal_entry_id", table_name="acc_journal_items")
    op.drop_table("acc_journal_items")
    op.drop_index("ix_acc_journal_entries_reference_number", table_name="acc_journal_entries")
    op.drop_index("ix_acc_journal_entries_entry_date", table_name="acc_journal_entries")
    op.drop_table("acc_journal_entries")
    op.drop_table("acc_tax_rates")
    op.drop_index("ix_acc_chart_of_accounts_name", table_name="acc_chart_of_accounts")
    op.drop_index("ix_acc_chart_of_accounts_code", table_name="acc_chart_of_accounts")
    op.drop_table("acc_chart_of_accounts")
    op.drop_table("acc_fiscal_years")
    op.drop_table("acc_currencies")
