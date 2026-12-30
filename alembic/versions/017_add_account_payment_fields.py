"""Add payment tracking fields to accounts

Revision ID: 017
Revises: 016
Create Date: 2026-02-22
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers
revision = "017"
down_revision = "016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("accounts", sa.Column("payment_url", sa.String(length=1000), nullable=True))
    op.add_column("accounts", sa.Column("payment_due_day", sa.Integer(), nullable=True))
    op.add_column("accounts", sa.Column("statement_close_day", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("accounts", "statement_close_day")
    op.drop_column("accounts", "payment_due_day")
    op.drop_column("accounts", "payment_url")
