"""Add properties and holdings

Revision ID: 002
Revises: 001
Create Date: 2024-01-02 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '002'
down_revision: Union[str, None] = '001'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Add is_manual column to accounts
    op.add_column('accounts', sa.Column('is_manual', sa.Boolean(), nullable=False, server_default='false'))

    # Create properties table
    op.create_table(
        'properties',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('name', sa.String(length=255), nullable=False),
        sa.Column('address', sa.String(length=500), nullable=False),
        sa.Column('city', sa.String(length=100), nullable=False),
        sa.Column('state', sa.String(length=50), nullable=False),
        sa.Column('zip_code', sa.String(length=20), nullable=False),
        sa.Column('purchase_date', sa.Date(), nullable=True),
        sa.Column('purchase_price', sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column('current_value', sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column('value_last_updated', sa.DateTime(), nullable=True),
        sa.Column('zillow_url', sa.Text(), nullable=True),
        sa.Column('zillow_zpid', sa.String(length=50), nullable=True),
        sa.Column('loan_account_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default='true'),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['loan_account_id'], ['accounts.id'], ),
        sa.PrimaryKeyConstraint('id')
    )

    # Create property_value_history table
    op.create_table(
        'property_value_history',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('property_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('date', sa.Date(), nullable=False),
        sa.Column('value', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('source', sa.String(length=50), nullable=False, server_default='manual'),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['property_id'], ['properties.id'], ),
        sa.PrimaryKeyConstraint('id')
    )

    # Create holdings table
    op.create_table(
        'holdings',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('account_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('ticker', sa.String(length=20), nullable=False),
        sa.Column('name', sa.String(length=255), nullable=True),
        sa.Column('shares', sa.Numeric(precision=14, scale=6), nullable=False),
        sa.Column('cost_basis', sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column('cost_basis_per_share', sa.Numeric(precision=14, scale=4), nullable=True),
        sa.Column('last_price', sa.Numeric(precision=14, scale=4), nullable=True),
        sa.Column('last_price_updated', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['account_id'], ['accounts.id'], ),
        sa.PrimaryKeyConstraint('id')
    )

    # Create indexes
    op.create_index('ix_holdings_account_id', 'holdings', ['account_id'])
    op.create_index('ix_holdings_ticker', 'holdings', ['ticker'])
    op.create_index('ix_property_value_history_property_id', 'property_value_history', ['property_id'])


def downgrade() -> None:
    op.drop_index('ix_property_value_history_property_id', table_name='property_value_history')
    op.drop_index('ix_holdings_ticker', table_name='holdings')
    op.drop_index('ix_holdings_account_id', table_name='holdings')
    op.drop_table('holdings')
    op.drop_table('property_value_history')
    op.drop_table('properties')
    op.drop_column('accounts', 'is_manual')
