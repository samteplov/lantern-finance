"""Remember when the user deliberately chose a transaction's category, including "Uncategorized".

Additive only: adds transactions.category_locked (NOT NULL, server default false).
Every existing row gets false, which keeps today's behaviour for all existing data:
rule re-runs still skip rows with a hand-set category (auto_categorized = false)
and still consider uncategorized rows. From now on, setting a category by hand -
including clearing it to Uncategorized - also sets the lock, so rule edits and
"Re-apply Rules" no longer put a category back on a transaction the user cleared.
"Reset to Auto" removes the lock.
"""

import sqlalchemy as sa

from alembic import op

revision = "028"
down_revision = "027"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "transactions",
        sa.Column("category_locked", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade():
    # Only forgets which uncategorized rows the user cleared on purpose; categories
    # themselves are untouched. Older code will again let rule re-runs categorize them.
    op.drop_column("transactions", "category_locked")
