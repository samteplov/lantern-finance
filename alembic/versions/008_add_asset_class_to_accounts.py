"""Add asset_class to accounts

Revision ID: 008
Revises: 007
Create Date: 2024-02-14
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers
revision = '008'
down_revision = '007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Create the enum type first
    asset_class_enum = sa.Enum(
        'cash', 'stocks', 'bonds', 'real_estate', 'crypto',
        'commodities', 'mixed', 'other', 'not_applicable',
        name='assetclass'
    )
    asset_class_enum.create(op.get_bind(), checkfirst=True)

    op.add_column(
        'accounts',
        sa.Column(
            'asset_class',
            asset_class_enum,
            nullable=False,
            server_default='other'
        )
    )


def downgrade() -> None:
    op.drop_column('accounts', 'asset_class')
    # Drop the enum type
    sa.Enum(name='assetclass').drop(op.get_bind(), checkfirst=True)
