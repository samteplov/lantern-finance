"""Remember SimpleFIN IDs of deleted accounts so sync does not recreate them.

Additive only: creates one new, empty table. No existing rows are changed.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "027"
down_revision = "026"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "deleted_simplefin_accounts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("simplefin_id", sa.String(255), nullable=False, unique=True),
        sa.Column("account_name", sa.String(255), nullable=False),
        sa.Column("institution", sa.String(255), nullable=True),
        sa.Column("deleted_at", sa.DateTime(), nullable=False),
    )


def downgrade():
    # Dropping the table only forgets the tombstones: after a downgrade, sync
    # will recreate any deleted account that is still in the SimpleFIN feed.
    op.drop_table("deleted_simplefin_accounts")
