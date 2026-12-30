"""Scope SimpleFIN transaction IDs to their account, preserving all rows.

Revision ID: 023
Revises: 022
"""
from alembic import op


revision = "023"
down_revision = "022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Install the replacement before dropping the stricter constraint. PostgreSQL
    # runs these DDL statements transactionally; no transaction rows are changed.
    op.create_unique_constraint(
        "uq_transaction_account_simplefin", "transactions", ["account_id", "simplefin_id"]
    )
    op.drop_constraint("transactions_simplefin_id_key", "transactions", type_="unique")


def downgrade() -> None:
    # Fail atomically if IDs have since been reused across accounts. Never delete
    # or rewrite financial data to make the older, stricter schema fit.
    op.create_unique_constraint(
        "transactions_simplefin_id_key", "transactions", ["simplefin_id"]
    )
    op.drop_constraint("uq_transaction_account_simplefin", "transactions", type_="unique")
