"""Add holding class field

Revision ID: 015
Revises: 014
Create Date: 2026-02-18
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers
revision = "015"
down_revision = "014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "holdings",
        sa.Column("holding_class", sa.String(length=40), nullable=False, server_default="uncategorized"),
    )
    op.alter_column("holdings", "holding_class", server_default=None)


def downgrade() -> None:
    op.drop_column("holdings", "holding_class")
