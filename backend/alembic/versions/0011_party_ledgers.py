"""Add party opening balances and supplier payment ownership."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0011_party_ledgers"
down_revision = "0010_offline_sale_idempotency"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("customers", sa.Column("opening_balance", sa.Numeric(12, 2), server_default="0", nullable=False))
    op.add_column("suppliers", sa.Column("opening_balance", sa.Numeric(12, 2), server_default="0", nullable=False))
    op.add_column("payments", sa.Column("supplier_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_payments_supplier_id_suppliers", "payments", "suppliers", ["supplier_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_payments_supplier_id", "payments", ["supplier_id"])
    op.execute("UPDATE payments p SET supplier_id = pu.supplier_id FROM purchases pu WHERE p.reference_type = 'purchase' AND p.reference_id = pu.id::text AND p.business_id = pu.business_id")


def downgrade() -> None:
    op.drop_index("ix_payments_supplier_id", table_name="payments")
    op.drop_constraint("fk_payments_supplier_id_suppliers", "payments", type_="foreignkey")
    op.drop_column("payments", "supplier_id")
    op.drop_column("suppliers", "opening_balance")
    op.drop_column("customers", "opening_balance")
