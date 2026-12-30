"""Add accounts.contributions_from_paycheck (ROADMAP P0-2).

Says whether contributions to an account are deducted from the paycheck before
it lands (TSP, 401(k)) or paid from money already counted as income (an IRA
funded from checking, a brokerage account, a HYSA). Monthly Net subtracts only
the second kind; the first is already missing from the paycheck.

Before this, Net skipped every retirement account's contributions, so an IRA
funded from checking left Net too high. To keep every existing total the same,
the backfill sets the flag on exactly the accounts marked retirement, which is
the old rule. Unticking it on an IRA is then the user's choice.

Additive: one NOT NULL boolean column with a server default; no other data is
touched. downgrade() drops the column, which loses only the setting.
"""

import sqlalchemy as sa
from alembic import op

revision = "030"
down_revision = "029"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "accounts",
        sa.Column("contributions_from_paycheck", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.execute("UPDATE accounts SET contributions_from_paycheck = TRUE WHERE is_retirement = TRUE")


def downgrade():
    op.drop_column("accounts", "contributions_from_paycheck")
