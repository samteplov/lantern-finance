"""Add per-account sync status fields

Revision ID: 013
Revises: 012
Create Date: 2026-02-17
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers
revision = "013"
down_revision = "012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("accounts", sa.Column("last_synced_at", sa.DateTime(), nullable=True))
    op.add_column("accounts", sa.Column("last_sync_error", sa.String(length=500), nullable=True))


def downgrade() -> None:
    op.drop_column("accounts", "last_sync_error")
    op.drop_column("accounts", "last_synced_at")
