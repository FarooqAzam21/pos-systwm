"""Add configurable transaction to account mappings.

Revision ID: 0014_account_mappings
Revises: 0013_accounting_foundation
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0014_account_mappings"
down_revision = "0013_accounting_foundation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("account_mappings",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("business_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("mapping_key", sa.String(100), nullable=False),
        sa.Column("account_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("business_id", "mapping_key", name="uq_account_mapping_business_key"))
    op.create_index("ix_account_mappings_business_id", "account_mappings", ["business_id"])
    op.create_index("ix_account_mappings_account_id", "account_mappings", ["account_id"])


def downgrade() -> None:
    op.drop_table("account_mappings")
