"""Persist editable rental expense categories."""

from alembic import op
import sqlalchemy as sa

revision = "026"
down_revision = "025"
branch_labels = None
depends_on = None

DEFAULTS = (
    "Mortgage payments",
    "Maintenance & repairs",
    "Capital improvements",
    "Property taxes",
    "Insurance",
    "Utilities",
    "Property management",
    "HOA fees",
    "Other",
)


def upgrade():
    categories = op.create_table(
        "rental_expense_categories",
        sa.Column("name", sa.String(100), primary_key=True),
        sa.Column("normalized_name", sa.String(100), nullable=False, unique=True),
        sa.Column("is_capital_improvement", sa.Boolean(), nullable=False),
    )
    op.bulk_insert(
        categories,
        [
            dict(
                name=n,
                normalized_name=n.casefold(),
                is_capital_improvement=n == "Capital improvements",
            )
            for n in DEFAULTS
        ],
    )
    with op.batch_alter_table("property_transactions") as batch:
        batch.create_foreign_key(
            "fk_property_transaction_rental_category",
            "rental_expense_categories",
            ["expense_category"],
            ["name"],
        )


def downgrade():
    with op.batch_alter_table("property_transactions") as batch:
        batch.drop_constraint(
            "fk_property_transaction_rental_category", type_="foreignkey"
        )
    op.drop_table("rental_expense_categories")
