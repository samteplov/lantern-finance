"""Add holding price source and TSP fund price cache

Revision ID: 014
Revises: 013
Create Date: 2026-02-18
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers
revision = "014"
down_revision = "013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "holdings",
        sa.Column("price_source", sa.String(length=20), nullable=False, server_default="yfinance"),
    )

    op.create_table(
        "tsp_fund_prices",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("fund_code", sa.String(length=20), nullable=False),
        sa.Column("price", sa.Numeric(14, 6), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("date", "fund_code", name="uq_tsp_fund_date"),
    )


def downgrade() -> None:
    op.drop_table("tsp_fund_prices")
    op.drop_column("holdings", "price_source")
