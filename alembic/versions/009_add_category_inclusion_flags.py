"""Add include_in_income and include_in_spending to categories

Revision ID: 009
Revises: 008
Create Date: 2024-02-15
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers
revision = '009'
down_revision = '008'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        'categories',
        sa.Column('include_in_income', sa.Boolean(), nullable=False, server_default='true')
    )
    op.add_column(
        'categories',
        sa.Column('include_in_spending', sa.Boolean(), nullable=False, server_default='true')
    )


def downgrade() -> None:
    op.drop_column('categories', 'include_in_spending')
    op.drop_column('categories', 'include_in_income')
