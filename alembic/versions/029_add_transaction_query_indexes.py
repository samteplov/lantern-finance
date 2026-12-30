"""Index transactions by category and by (account, date) (ROADMAP PERF-4).

Additive only: two new indexes, no data or column changes.
- ix_transactions_category_id: category totals, drilldowns, budgets, and the
  category-delete/rule queries filter transactions by category_id.
- ix_transactions_account_id_date: account detail pages, balances and sync look
  up an account's transactions in a date range.

The existing ix_transactions_account_id (from 001) is kept, though the new
composite index covers it, because migrations here never drop anything as a side
effect. Building both is quick on a single user's data; the deploy stops the app
and worker first anyway. IF NOT EXISTS makes a re-run harmless.
"""

from alembic import op

revision = "029"
down_revision = "028"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index("ix_transactions_category_id", "transactions", ["category_id"], if_not_exists=True)
    op.create_index("ix_transactions_account_id_date", "transactions", ["account_id", "date"], if_not_exists=True)


def downgrade():
    op.drop_index("ix_transactions_account_id_date", table_name="transactions", if_exists=True)
    op.drop_index("ix_transactions_category_id", table_name="transactions", if_exists=True)
