"""payment.kind (fee | deposit) and weekly mess menu

Revision ID: a1d3e5f7b9c2
Revises: c570c31aa9af
Create Date: 2026-12-07 10:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel

revision: str = 'a1d3e5f7b9c2'
down_revision: Union[str, Sequence[str], None] = 'c570c31aa9af'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    paymentkind = sa.Enum('fee', 'deposit', name='paymentkind')
    paymentkind.create(op.get_bind(), checkfirst=True)  # Postgres needs the type first; no-op on SQLite
    with op.batch_alter_table('payment', schema=None) as batch_op:
        batch_op.add_column(sa.Column('kind', paymentkind, nullable=False, server_default='fee'))
        batch_op.create_index(batch_op.f('ix_payment_kind'), ['kind'], unique=False)

    op.create_table('messmenu',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('organization_id', sa.Integer(), nullable=False),
    sa.Column('hostel_id', sa.Integer(), nullable=False),
    sa.Column('weekday', sa.Integer(), nullable=False),
    sa.Column('meal', sa.Enum('breakfast', 'lunch', 'dinner', name='meal'), nullable=False),
    sa.Column('items', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('updated_by', sa.Integer(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['hostel_id'], ['hostel.id'], ),
    sa.ForeignKeyConstraint(['organization_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['updated_by'], ['user.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('hostel_id', 'weekday', 'meal')
    )
    with op.batch_alter_table('messmenu', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_messmenu_hostel_id'), ['hostel_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_messmenu_organization_id'), ['organization_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('messmenu', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_messmenu_organization_id'))
        batch_op.drop_index(batch_op.f('ix_messmenu_hostel_id'))
    op.drop_table('messmenu')
    sa.Enum(name='meal').drop(op.get_bind(), checkfirst=True)

    with op.batch_alter_table('payment', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_payment_kind'))
        batch_op.drop_column('kind')
    sa.Enum(name='paymentkind').drop(op.get_bind(), checkfirst=True)
