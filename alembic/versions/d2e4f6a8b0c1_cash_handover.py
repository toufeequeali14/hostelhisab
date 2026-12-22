"""cash handover: manager hands the day's cash to the owner, owner confirms

Revision ID: d2e4f6a8b0c1
Revises: c9d1e3f5a7b2
Create Date: 2026-12-22 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel

revision: str = 'd2e4f6a8b0c1'
down_revision: Union[str, Sequence[str], None] = 'c9d1e3f5a7b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('cashhandover',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('organization_id', sa.Integer(), nullable=False),
    sa.Column('hostel_id', sa.Integer(), nullable=False),
    sa.Column('day', sa.Date(), nullable=False),
    sa.Column('expected', sa.Integer(), nullable=False),
    sa.Column('handed_over', sa.Integer(), nullable=False),
    sa.Column('note', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('submitted_by', sa.Integer(), nullable=False),
    sa.Column('status', sa.Enum('pending', 'received', name='handoverstatus'), nullable=False),
    sa.Column('received_amount', sa.Integer(), nullable=True),
    sa.Column('owner_note', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('received_by', sa.Integer(), nullable=True),
    sa.Column('received_at', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['hostel_id'], ['hostel.id'], ),
    sa.ForeignKeyConstraint(['organization_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['received_by'], ['user.id'], ),
    sa.ForeignKeyConstraint(['submitted_by'], ['user.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('hostel_id', 'day')
    )
    for col in ('organization_id', 'hostel_id', 'day', 'status', 'created_at'):
        op.create_index(op.f(f'ix_cashhandover_{col}'), 'cashhandover', [col], unique=False)


def downgrade() -> None:
    for col in ('organization_id', 'hostel_id', 'day', 'status', 'created_at'):
        op.drop_index(op.f(f'ix_cashhandover_{col}'), table_name='cashhandover')
    op.drop_table('cashhandover')
