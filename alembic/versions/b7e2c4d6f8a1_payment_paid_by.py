"""payment.paid_by: who handed over the money (cash from a father, brother, ...)

Revision ID: b7e2c4d6f8a1
Revises: a1d3e5f7b9c2
Create Date: 2026-12-09 10:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel

revision: str = 'b7e2c4d6f8a1'
down_revision: Union[str, Sequence[str], None] = 'a1d3e5f7b9c2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('payment', schema=None) as batch_op:
        batch_op.add_column(sa.Column('paid_by', sqlmodel.sql.sqltypes.AutoString(), nullable=False,
                                      server_default=''))


def downgrade() -> None:
    with op.batch_alter_table('payment', schema=None) as batch_op:
        batch_op.drop_column('paid_by')
