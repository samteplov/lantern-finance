"""Add is_liquid and is_retirement to accounts

Revision ID: 006
Revises: 005
Create Date: 2024-02-14

"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "006"
down_revision = "005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "accounts",
        sa.Column("is_liquid", sa.Boolean(), nullable=False, server_default="true"),
    )
    op.add_column(
        "accounts",
        sa.Column("is_retirement", sa.Boolean(), nullable=False, server_default="false"),
    )


def downgrade() -> None:
    op.drop_column("accounts", "is_retirement")
    op.drop_column("accounts", "is_liquid")
