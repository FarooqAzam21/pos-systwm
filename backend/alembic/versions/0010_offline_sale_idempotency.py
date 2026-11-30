"""Add a per workspace client transaction key for offline sale retries."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0010_offline_sale_idempotency"
down_revision = "0009_staff_activation_rbac"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sales", sa.Column("client_transaction_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_unique_constraint(
        "uq_sales_business_client_transaction", "sales", ["business_id", "client_transaction_id"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_sales_business_client_transaction", "sales", type_="unique")
    op.drop_column("sales", "client_transaction_id")
