"""Add savings/investments inclusion flag to categories

Revision ID: 011
Revises: 010
Create Date: 2026-02-15
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers
revision = "011"
down_revision = "010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "categories",
        sa.Column(
            "include_in_savings_investments",
            sa.Boolean(),
            nullable=False,
            server_default="false",
        ),
    )

    # Backfill likely existing categories so current behavior keeps working.
    op.execute(
        """
        UPDATE categories
        SET include_in_savings_investments = true
        WHERE lower(name) IN (
            'savings',
            'saving',
            'investment',
            'investments',
            'retirement contribution',
            'retirement contributions'
        );
        """
    )


def downgrade() -> None:
    op.drop_column("categories", "include_in_savings_investments")
