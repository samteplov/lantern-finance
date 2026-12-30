"""Add plan_settings.monthly_mortgage_payment and mortgage_interest_rate (ROADMAP C-7).

The plan used one "debt payment" for everything and applied it only to debts
not linked to a property, while property equity grew at the appreciation rate
and the mortgage was never paid down. Mortgages now get their own payment and
rate: the payment amortizes the property-linked loans, and equity is the
projected value minus the remaining mortgage.

Additive: two NOT NULL columns with server defaults. A payment of 0 (the
default for the existing plan) holds the mortgage balance flat, as the
projection did before; equity now grows with the property's value rather than
with equity itself (C-7), and returns compound annually-effective (C-17).
downgrade() drops the columns, losing only those two settings.
"""

import sqlalchemy as sa
from alembic import op

revision = "031"
down_revision = "030"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "plan_settings",
        sa.Column("monthly_mortgage_payment", sa.Numeric(12, 2), nullable=False, server_default="0.00"),
    )
    op.add_column(
        "plan_settings",
        sa.Column("mortgage_interest_rate", sa.Numeric(5, 2), nullable=False, server_default="6.00"),
    )


def downgrade():
    op.drop_column("plan_settings", "mortgage_interest_rate")
    op.drop_column("plan_settings", "monthly_mortgage_payment")
