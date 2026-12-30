"""Add ownership_percent to properties

Revision ID: 007
Revises: 006
Create Date: 2024-02-14
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers
revision = '007'
down_revision = '006'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        'properties',
        sa.Column('ownership_percent', sa.Numeric(5, 2), nullable=False, server_default='100.00')
    )


def downgrade() -> None:
    op.drop_column('properties', 'ownership_percent')
