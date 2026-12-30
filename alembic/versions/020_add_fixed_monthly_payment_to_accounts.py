"""Add fixed monthly payment amount to accounts

Revision ID: 020
Revises: 019
Create Date: 2026-03-29
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers
revision = "020"
down_revision = "019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "accounts",
        sa.Column("fixed_monthly_payment", sa.Numeric(12, 2), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("accounts", "fixed_monthly_payment")
