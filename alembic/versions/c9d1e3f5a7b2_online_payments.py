"""online payments: student sends to the owner's JazzCash / Easypaisa / bank, owner verifies

Revision ID: c9d1e3f5a7b2
Revises: b7e2c4d6f8a1
Create Date: 2026-12-09 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel

revision: str = 'c9d1e3f5a7b2'
down_revision: Union[str, Sequence[str], None] = 'b7e2c4d6f8a1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('onlinepayment',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('organization_id', sa.Integer(), nullable=False),
    sa.Column('hostel_id', sa.Integer(), nullable=False),
    sa.Column('student_id', sa.Integer(), nullable=False),
    sa.Column('invoice_id', sa.Integer(), nullable=False),
    sa.Column('amount', sa.Integer(), nullable=False),
    sa.Column('method', sa.Enum('cash', 'jazzcash', 'easypaisa', 'bank', name='paymentmethod',
                                create_type=False), nullable=False),
    sa.Column('account', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('reference', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('screenshot', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
    sa.Column('status', sa.Enum('pending', 'verified', 'rejected', name='onlinepaymentstatus'), nullable=False),
    sa.Column('note', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('payment_id', sa.Integer(), nullable=True),
    sa.Column('decided_by', sa.Integer(), nullable=True),
    sa.Column('decided_at', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['decided_by'], ['user.id'], ),
    sa.ForeignKeyConstraint(['hostel_id'], ['hostel.id'], ),
    sa.ForeignKeyConstraint(['invoice_id'], ['feeinvoice.id'], ),
    sa.ForeignKeyConstraint(['organization_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['payment_id'], ['payment.id'], ),
    sa.ForeignKeyConstraint(['student_id'], ['student.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    for col in ('created_at', 'hostel_id', 'invoice_id', 'organization_id', 'status', 'student_id'):
        op.create_index(op.f(f'ix_onlinepayment_{col}'), 'onlinepayment', [col], unique=False)


def downgrade() -> None:
    op.drop_table('onlinepayment')
    sa.Enum(name='onlinepaymentstatus').drop(op.get_bind(), checkfirst=True)
