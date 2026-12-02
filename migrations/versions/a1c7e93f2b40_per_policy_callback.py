"""per-policy callback: mode + custom webhook config on policies and runs

Revision ID: a1c7e93f2b40
Revises: f4a9c1b8e260
Create Date: 2026-07-25 16:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = 'a1c7e93f2b40'
down_revision = 'f4a9c1b8e260'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('approval_policies', schema=None) as b:
        b.add_column(sa.Column('callback_mode', sa.String(length=16), nullable=True))
        b.add_column(sa.Column('callback_config', sa.JSON(), nullable=True))
    with op.batch_alter_table('approval_runs', schema=None) as b:
        b.add_column(sa.Column('callback_mode', sa.String(length=16), nullable=True))
        b.add_column(sa.Column('callback_config', sa.JSON(), nullable=True))


def downgrade():
    with op.batch_alter_table('approval_runs', schema=None) as b:
        b.drop_column('callback_config')
        b.drop_column('callback_mode')
    with op.batch_alter_table('approval_policies', schema=None) as b:
        b.drop_column('callback_config')
        b.drop_column('callback_mode')
