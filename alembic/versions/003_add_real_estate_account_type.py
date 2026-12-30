"""Add real_estate account type

Revision ID: 003
Revises: 002
Create Date: 2024-02-14

"""
from alembic import op

# revision identifiers, used by Alembic.
revision = "003"
down_revision = "002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Add 'real_estate' to the account_type enum
    op.execute("ALTER TYPE accounttype ADD VALUE IF NOT EXISTS 'real_estate'")


def downgrade() -> None:
    # PostgreSQL doesn't support removing enum values easily
    # Would need to recreate the type, which is complex
    pass
