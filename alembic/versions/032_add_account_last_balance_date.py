"""Add accounts.last_balance_date (ROADMAP C-16).

The date the bank says the last synced balance is as of (SimpleFIN's
balance-date). last_synced_at is stamped on every successful account sync, even
when the institution connection is broken and SimpleFIN keeps returning an old
balance, so the forecast couldn't tell a fresh balance from a stale one. It now
counts a balance as of the earlier of the two.

Additive: one nullable column, filled in by the next sync; no data is touched.
downgrade() drops it.
"""

import sqlalchemy as sa
from alembic import op

revision = "032"
down_revision = "031"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("accounts", sa.Column("last_balance_date", sa.Date(), nullable=True))


def downgrade():
    op.drop_column("accounts", "last_balance_date")
