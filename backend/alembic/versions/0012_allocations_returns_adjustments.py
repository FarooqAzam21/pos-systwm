"""Add payment allocations, idempotency, purchase returns and party adjustments."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0012_party_financial_records"
down_revision = "0011_party_ledgers"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("payments", sa.Column("idempotency_key", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_unique_constraint("uq_payments_business_idempotency_key", "payments", ["business_id", "idempotency_key"])
    op.create_table(
        "payment_allocations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("business_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("payment_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("payments.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("invoice_type", sa.String(16), nullable=False),
        sa.Column("invoice_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("allocation_key", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("payment_id", "allocation_key", "invoice_type", "invoice_id", name="uq_payment_allocation_batch_invoice"),
        sa.CheckConstraint("invoice_type IN ('sale', 'purchase') AND amount > 0", name="ck_payment_allocation_valid"),
    )
    op.create_index("ix_payment_allocations_business_id", "payment_allocations", ["business_id"])
    op.create_index("ix_payment_allocations_payment_id", "payment_allocations", ["payment_id"])
    op.create_index("ix_payment_allocations_business_invoice", "payment_allocations", ["business_id", "invoice_type", "invoice_id"])
    op.execute("""INSERT INTO payment_allocations (id,business_id,payment_id,invoice_type,invoice_id,allocation_key,amount)
        SELECT gen_random_uuid(),p.business_id,p.id,'purchase',pu.id,gen_random_uuid(),p.amount FROM payments p
        JOIN purchases pu ON p.reference_type='purchase' AND p.reference_id=pu.id::text AND p.business_id=pu.business_id
        UNION ALL
        SELECT gen_random_uuid(),p.business_id,p.id,'sale',s.id,gen_random_uuid(),p.amount FROM payments p
        JOIN sales s ON p.reference_type IN ('sale','customer_payment') AND p.reference_id=s.id::text AND p.business_id=s.business_id""")
    op.create_table(
        "party_adjustments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("business_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("party_type", sa.String(16), nullable=False),
        sa.Column("party_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("direction", sa.String(8), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("reference", sa.String(100)),
        sa.Column("reversal_of", postgresql.UUID(as_uuid=True), sa.ForeignKey("party_adjustments.id", ondelete="RESTRICT"), unique=True),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("party_type IN ('customer','supplier') AND direction IN ('debit','credit') AND amount > 0", name="ck_party_adjustment_valid"),
    )
    op.create_index("ix_party_adjustments_business_id", "party_adjustments", ["business_id"])
    op.create_index("ix_party_adjustments_party_id", "party_adjustments", ["party_id"])
    op.create_index("ix_party_adjustments_business_party", "party_adjustments", ["business_id", "party_type", "party_id"])
    op.create_table(
        "purchase_returns",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("business_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("purchase_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("purchases.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("supplier_credit", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("notes", sa.Text()),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_purchase_returns_business_id", "purchase_returns", ["business_id"])
    op.create_index("ix_purchase_returns_purchase_id", "purchase_returns", ["purchase_id"])
    op.create_index("ix_purchase_returns_business_date", "purchase_returns", ["business_id", "created_at"])
    op.create_table(
        "purchase_return_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("business_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("return_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("purchase_returns.id", ondelete="CASCADE"), nullable=False),
        sa.Column("purchase_item_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("purchase_items.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("quantity", sa.Numeric(12, 2), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.CheckConstraint("quantity > 0 AND amount > 0", name="ck_purchase_return_item_positive"),
    )
    op.create_index("ix_purchase_return_items_business_id", "purchase_return_items", ["business_id"])
    op.create_index("ix_purchase_return_items_return_id", "purchase_return_items", ["return_id"])


def downgrade() -> None:
    op.drop_table("purchase_return_items")
    op.drop_table("purchase_returns")
    op.drop_table("party_adjustments")
    op.drop_table("payment_allocations")
    op.drop_constraint("uq_payments_business_idempotency_key", "payments", type_="unique")
    op.drop_column("payments", "idempotency_key")
