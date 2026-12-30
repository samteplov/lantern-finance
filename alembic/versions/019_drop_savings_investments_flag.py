"""Drop legacy savings/investments category flag

Revision ID: 019
Revises: 018
Create Date: 2026-03-08
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers
revision = "019"
down_revision = "018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column("categories", "include_in_savings_investments")


def downgrade() -> None:
    op.add_column(
        "categories",
        sa.Column(
            "include_in_savings_investments",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.alter_column(
        "categories",
        "include_in_savings_investments",
        server_default=None,
    )
