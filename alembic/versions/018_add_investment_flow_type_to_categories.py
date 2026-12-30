"""Add investment flow type to categories

Revision ID: 018
Revises: 017
Create Date: 2026-03-08
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers
revision = "018"
down_revision = "017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "categories",
        sa.Column(
            "investment_flow_type",
            sa.String(length=30),
            nullable=False,
            server_default="none",
        ),
    )

    # Backfill common existing category names for a safe transition.
    op.execute(
        """
        UPDATE categories
        SET investment_flow_type = CASE
            WHEN lower(trim(name)) = 'contributions' THEN 'contribution'
            WHEN lower(trim(name)) = 'employer match' THEN 'employer_match'
            WHEN lower(trim(name)) IN ('withdrawal', 'withdrawals') THEN 'withdrawal'
            ELSE 'none'
        END
        """
    )

    op.alter_column("categories", "investment_flow_type", server_default=None)


def downgrade() -> None:
    op.drop_column("categories", "investment_flow_type")
