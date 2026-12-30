"""Add transactions.notes (ROADMAP UI-16).

A free-text note the user can add while editing a transaction inline. Sync
never writes it, so notes survive re-syncs.

Additive: one nullable column; no data is touched. downgrade() drops it.
"""

import sqlalchemy as sa
from alembic import op

revision = "033"
down_revision = "032"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("transactions", sa.Column("notes", sa.Text(), nullable=True))


def downgrade():
    op.drop_column("transactions", "notes")
