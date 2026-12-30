"""Add category_rules table, drop keywords, add transactions.auto_categorized

Revision ID: 022
Revises: 021
Create Date: 2026-09-13
"""
import uuid
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "022"
down_revision = "021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "category_rules",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("category_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("pattern", sa.String(length=255), nullable=False),
        sa.Column("match_type", sa.String(length=20), nullable=False, server_default="contains"),
        sa.Column("is_exclusion", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["category_id"], ["categories.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_category_rules_category_id", "category_rules", ["category_id"])
    op.create_index(
        "ix_category_rules_is_exclusion_priority", "category_rules", ["is_exclusion", "priority"]
    )

    op.add_column(
        "transactions",
        sa.Column("auto_categorized", sa.Boolean(), nullable=False, server_default="false"),
    )

    # Backfill category_rules from categories.keywords while the column still exists.
    conn = op.get_bind()
    category_rules_table = sa.table(
        "category_rules",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("category_id", postgresql.UUID(as_uuid=True)),
        sa.column("pattern", sa.String),
        sa.column("match_type", sa.String),
        sa.column("is_exclusion", sa.Boolean),
        sa.column("priority", sa.Integer),
        sa.column("created_at", sa.DateTime),
    )

    rows = conn.execute(
        sa.text("SELECT id, keywords FROM categories WHERE keywords IS NOT NULL")
    ).fetchall()

    rule_rows = []
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for category_id, keywords in rows:
        if not keywords:
            continue
        seen = set()
        for kw in keywords:
            normalized = (kw or "").strip().lower()
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            rule_rows.append(
                {
                    "id": uuid.uuid4(),
                    "category_id": category_id,
                    "pattern": normalized,
                    "match_type": "contains",
                    "is_exclusion": False,
                    "priority": 100,
                    "created_at": now,
                }
            )

    if rule_rows:
        op.bulk_insert(category_rules_table, rule_rows)

    op.drop_column("categories", "keywords")


def downgrade() -> None:
    op.add_column(
        "categories",
        sa.Column("keywords", postgresql.ARRAY(sa.String()), nullable=True),
    )
    # Best-effort reconstruction: only plain, non-exclusion "contains" rules map
    # cleanly back to a flat keyword array. Word/starts_with/exact/regex rules
    # and exclusion rules aren't representable and are dropped on downgrade.
    op.execute(
        """
        UPDATE categories c
        SET keywords = sub.kw_array
        FROM (
            SELECT category_id, array_agg(pattern ORDER BY pattern) AS kw_array
            FROM category_rules
            WHERE match_type = 'contains' AND is_exclusion = false
            GROUP BY category_id
        ) sub
        WHERE c.id = sub.category_id
        """
    )

    op.drop_index("ix_category_rules_is_exclusion_priority", table_name="category_rules")
    op.drop_index("ix_category_rules_category_id", table_name="category_rules")
    op.drop_table("category_rules")
    op.drop_column("transactions", "auto_categorized")
