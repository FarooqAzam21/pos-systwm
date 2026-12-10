"""Add ERP accounting foundation.

Revision ID: 0013_accounting_foundation
Revises: 0012_party_financial_records
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0013_accounting_foundation"
down_revision = "0012_party_financial_records"
branch_labels = None
depends_on = None

# Create the named PostgreSQL types explicitly with checkfirst below. Setting
# create_type=False prevents SQLAlchemy's create_table hooks from trying to
# create the same enum a second time when those enums are used by table columns.
account_type = postgresql.ENUM(
    "asset", "liability", "equity", "revenue", "expense",
    name="account_type", create_type=False,
)
journal_status = postgresql.ENUM(
    "draft", "posted", "reversed", name="journal_status", create_type=False,
)


def upgrade() -> None:
    account_type.create(op.get_bind(), checkfirst=True)
    journal_status.create(op.get_bind(), checkfirst=True)
    op.create_table("business_branches",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("business_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code", sa.String(30), nullable=False), sa.Column("name", sa.String(120), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("business_id", "code", name="uq_branch_business_code"))
    op.create_index("ix_business_branches_business_id", "business_branches", ["business_id"])
    op.create_table("accounting_periods",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("business_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(80), nullable=False), sa.Column("starts_on", sa.Date(), nullable=False), sa.Column("ends_on", sa.Date(), nullable=False),
        sa.Column("is_closed", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("business_id", "name", name="uq_period_business_name"), sa.CheckConstraint("ends_on >= starts_on", name="ck_period_date_order"))
    op.create_index("ix_accounting_periods_business_id", "accounting_periods", ["business_id"])
    op.create_table("accounts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("business_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code", sa.String(30), nullable=False), sa.Column("name", sa.String(160), nullable=False),
        sa.Column("account_type", account_type, nullable=False), sa.Column("parent_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("accounts.id", ondelete="RESTRICT")),
        sa.Column("description", sa.String(500)), sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("is_system", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("business_id", "code", name="uq_account_business_code"),
        sa.CheckConstraint("length(trim(code)) > 0 AND length(trim(name)) > 0", name="ck_account_names_present"))
    op.create_index("ix_accounts_business_id", "accounts", ["business_id"])
    op.create_index("ix_accounts_parent_id", "accounts", ["parent_id"])
    op.create_table("journal_entries",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("business_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("accounting_periods.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("reference", sa.String(40), nullable=False), sa.Column("journal_type", sa.String(30), nullable=False),
        sa.Column("transaction_date", sa.Date(), nullable=False), sa.Column("description", sa.String(500), nullable=False),
        sa.Column("source_type", sa.String(40)), sa.Column("source_id", sa.String(100)), sa.Column("status", journal_status, nullable=False),
        sa.Column("reversal_of", postgresql.UUID(as_uuid=True), sa.ForeignKey("journal_entries.id", ondelete="RESTRICT")),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("posted_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False), sa.Column("posted_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("business_id", "reference", name="uq_journal_business_reference"),
        sa.UniqueConstraint("business_id", "source_type", "source_id", name="uq_journal_business_source"),
        sa.UniqueConstraint("reversal_of", name="uq_journal_entries_reversal_of"))
    op.create_index("ix_journal_entries_business_id", "journal_entries", ["business_id"])
    op.create_index("ix_journal_entries_period_id", "journal_entries", ["period_id"])
    op.create_index("ix_journal_business_date", "journal_entries", ["business_id", "transaction_date"])
    op.create_table("journal_lines",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("business_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("journal_entry_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("journal_entries.id", ondelete="CASCADE"), nullable=False),
        sa.Column("account_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("debit", sa.Numeric(14, 2), server_default="0", nullable=False), sa.Column("credit", sa.Numeric(14, 2), server_default="0", nullable=False),
        sa.Column("description", sa.String(300)), sa.Column("party_type", sa.String(20)), sa.Column("party_id", postgresql.UUID(as_uuid=True)),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("business_branches.id", ondelete="RESTRICT")),
        sa.CheckConstraint("debit >= 0 AND credit >= 0 AND ((debit > 0 AND credit = 0) OR (credit > 0 AND debit = 0))", name="ck_journal_line_one_sided"))
    op.create_index("ix_journal_lines_business_id", "journal_lines", ["business_id"])
    op.create_index("ix_journal_lines_journal_entry_id", "journal_lines", ["journal_entry_id"])
    op.create_index("ix_journal_lines_account_id", "journal_lines", ["account_id"])
    op.create_index("ix_journal_lines_business_account", "journal_lines", ["business_id", "account_id"])


def downgrade() -> None:
    op.drop_table("journal_lines")
    op.drop_table("journal_entries")
    op.drop_table("accounts")
    op.drop_table("accounting_periods")
    op.drop_table("business_branches")
    journal_status.drop(op.get_bind(), checkfirst=True)
    account_type.drop(op.get_bind(), checkfirst=True)
