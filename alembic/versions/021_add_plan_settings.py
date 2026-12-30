"""Add plan settings table

Revision ID: 021
Revises: 020
Create Date: 2026-03-29
"""
from alembic import op
import sqlalchemy as sa


revision = "021"
down_revision = "020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "plan_settings",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("projection_years", sa.Integer(), nullable=False),
        sa.Column("cash_return_rate", sa.Numeric(5, 2), nullable=False),
        sa.Column("taxable_return_rate", sa.Numeric(5, 2), nullable=False),
        sa.Column("retirement_return_rate", sa.Numeric(5, 2), nullable=False),
        sa.Column("real_estate_return_rate", sa.Numeric(5, 2), nullable=False),
        sa.Column("liability_interest_rate", sa.Numeric(5, 2), nullable=False),
        sa.Column("monthly_cash_contribution", sa.Numeric(12, 2), nullable=False),
        sa.Column("monthly_taxable_contribution", sa.Numeric(12, 2), nullable=False),
        sa.Column("monthly_retirement_contribution", sa.Numeric(12, 2), nullable=False),
        sa.Column("monthly_employer_match", sa.Numeric(12, 2), nullable=False),
        sa.Column("monthly_real_estate_contribution", sa.Numeric(12, 2), nullable=False),
        sa.Column("monthly_liability_payment", sa.Numeric(12, 2), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("plan_settings")
