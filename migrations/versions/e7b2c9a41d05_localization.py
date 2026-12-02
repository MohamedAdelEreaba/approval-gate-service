"""localization: database-driven locales and translations

Revision ID: e7b2c9a41d05
Revises: d3f8a1c25e70
Create Date: 2026-07-24 21:40:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = 'e7b2c9a41d05'
down_revision = 'd3f8a1c25e70'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'locales',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('code', sa.String(length=16), nullable=True),
        sa.Column('name', sa.String(length=64), nullable=True),
        sa.Column('dir', sa.String(length=3), nullable=True),
        sa.Column('enabled', sa.Boolean(), nullable=True),
        sa.Column('is_default', sa.Boolean(), nullable=True),
        sa.Column('sort_order', sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('locales', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_locales_code'), ['code'], unique=True)

    op.create_table(
        'translations',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('locale_id', sa.Integer(), nullable=True),
        sa.Column('key', sa.String(length=128), nullable=True),
        sa.Column('value', sa.Text(), nullable=True),
        sa.Column('updated_by', sa.String(length=191), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['locale_id'], ['locales.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('locale_id', 'key', name='uq_locale_key'),
    )
    with op.batch_alter_table('translations', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_translations_key'), ['key'], unique=False)
        batch_op.create_index(batch_op.f('ix_translations_locale_id'), ['locale_id'], unique=False)


def downgrade():
    with op.batch_alter_table('translations', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_translations_locale_id'))
        batch_op.drop_index(batch_op.f('ix_translations_key'))
    op.drop_table('translations')
    with op.batch_alter_table('locales', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_locales_code'))
    op.drop_table('locales')
