"""Team roles (staff, technician), staff permissions, technician logins, work log.

Revision ID: e3f5a7b9c1d2
Revises: d2e4f6a8b0c1
Create Date: 2026-12-22
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'e3f5a7b9c1d2'
down_revision: Union[str, Sequence[str], None] = 'd2e4f6a8b0c1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            op.execute("ALTER TYPE role ADD VALUE IF NOT EXISTS 'staff'")
            op.execute("ALTER TYPE role ADD VALUE IF NOT EXISTS 'technician'")
    roles = ('owner', 'manager', 'staff', 'technician', 'student')
    with op.batch_alter_table('user') as b:
        b.add_column(sa.Column('permissions', sa.JSON(), nullable=False, server_default='[]'))
        if op.get_bind().dialect.name != "postgresql":  # SQLite keeps enums as VARCHAR(longest value)
            b.alter_column('role', existing_type=sa.Enum('owner', 'manager', 'student', name='role'),
                           type_=sa.Enum(*roles, name='role'), existing_nullable=False)
    with op.batch_alter_table('worker') as b:
        b.add_column(sa.Column('user_id', sa.Integer(), nullable=True))
        b.create_index('ix_worker_user_id', ['user_id'])
        b.create_foreign_key('fk_worker_user_id', 'user', ['user_id'], ['id'])
    op.create_table(
        'worklog',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('organization_id', sa.Integer(), sa.ForeignKey('organization.id'), nullable=False),
        sa.Column('hostel_id', sa.Integer(), sa.ForeignKey('hostel.id'), nullable=False),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('user.id'), nullable=False),
        sa.Column('area', sa.String(), nullable=False),
        sa.Column('description', sa.String(), nullable=False),
        sa.Column('photos', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    for col in ('organization_id', 'hostel_id', 'user_id', 'created_at'):
        op.create_index(f'ix_worklog_{col}', 'worklog', [col])


def downgrade() -> None:
    op.drop_table('worklog')
    with op.batch_alter_table('worker') as b:
        b.drop_constraint('fk_worker_user_id', type_='foreignkey')
        b.drop_index('ix_worker_user_id')
        b.drop_column('user_id')
    with op.batch_alter_table('user') as b:
        b.drop_column('permissions')
