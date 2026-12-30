"""Property rental allocations, private PDF receipts, and investment basis."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "025"
down_revision = "024"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "properties",
        sa.Column("initial_cash_invested", sa.Numeric(14, 2), nullable=True),
    )
    op.create_table(
        "property_transactions",
        sa.Column(
            "transaction_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("transactions.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "property_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("properties.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("expense_category", sa.String(100), nullable=False),
    )
    op.create_index(
        "ix_property_transactions_property_id", "property_transactions", ["property_id"]
    )
    op.create_table(
        "property_receipts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "transaction_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("property_transactions.transaction_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
    )
    op.create_index(
        "ix_property_receipts_transaction_id", "property_receipts", ["transaction_id"]
    )


def downgrade():
    op.drop_table("property_receipts")
    op.drop_table("property_transactions")
    op.drop_column("properties", "initial_cash_invested")
