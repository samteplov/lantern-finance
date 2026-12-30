"""Add real estate cash flow inclusion flags to categories

Revision ID: 010
Revises: 009
Create Date: 2026-02-15
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers
revision = "010"
down_revision = "009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "categories",
        sa.Column(
            "include_in_real_estate_income",
            sa.Boolean(),
            nullable=False,
            server_default="false",
        ),
    )
    op.add_column(
        "categories",
        sa.Column(
            "include_in_real_estate_expense",
            sa.Boolean(),
            nullable=False,
            server_default="false",
        ),
    )

    # Helpful defaults for common naming patterns.
    op.execute(
        """
        UPDATE categories
        SET include_in_real_estate_income = true
        WHERE lower(name) IN ('rental income', 'rent income');
        """
    )
    op.execute(
        """
        UPDATE categories
        SET include_in_real_estate_expense = true
        WHERE lower(name) IN ('rental expense', 'rental expenses', 'rent expense', 'rent expenses');
        """
    )


def downgrade() -> None:
    op.drop_column("categories", "include_in_real_estate_expense")
    op.drop_column("categories", "include_in_real_estate_income")
