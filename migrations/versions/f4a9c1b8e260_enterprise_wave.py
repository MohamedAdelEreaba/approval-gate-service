"""enterprise wave: settings, freeze windows, password resets, policy change
requests, SLA, re-approval, notification prefs

Revision ID: f4a9c1b8e260
Revises: e7b2c9a41d05
Create Date: 2026-07-25 10:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = 'f4a9c1b8e260'
down_revision = 'e7b2c9a41d05'
branch_labels = None
depends_on = None


def upgrade():
    # -- new tables ----------------------------------------------------------
    op.create_table(
        'settings',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('key', sa.String(length=128), nullable=True),
        sa.Column('value', sa.JSON(), nullable=True),
        sa.Column('updated_by', sa.String(length=191), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('settings', schema=None) as b:
        b.create_index(b.f('ix_settings_key'), ['key'], unique=True)

    op.create_table(
        'password_resets',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=True),
        sa.Column('token_hash', sa.String(length=64), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('expires_at', sa.DateTime(), nullable=True),
        sa.Column('used', sa.Boolean(), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('password_resets', schema=None) as b:
        b.create_index(b.f('ix_password_resets_token_hash'), ['token_hash'], unique=False)
        b.create_index(b.f('ix_password_resets_user_id'), ['user_id'], unique=False)

    op.create_table(
        'freeze_windows',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=191), nullable=True),
        sa.Column('starts_at', sa.DateTime(), nullable=True),
        sa.Column('ends_at', sa.DateTime(), nullable=True),
        sa.Column('environment_pattern', sa.String(length=191), nullable=True),
        sa.Column('reason', sa.Text(), nullable=True),
        sa.Column('enabled', sa.Boolean(), nullable=True),
        sa.Column('created_by', sa.String(length=191), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('freeze_windows', schema=None) as b:
        b.create_index(b.f('ix_freeze_windows_starts_at'), ['starts_at'], unique=False)
        b.create_index(b.f('ix_freeze_windows_ends_at'), ['ends_at'], unique=False)

    op.create_table(
        'policy_change_requests',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('policy_id', sa.Integer(), nullable=True),
        sa.Column('policy_key', sa.String(length=64), nullable=True),
        sa.Column('action', sa.String(length=16), nullable=True),
        sa.Column('proposed', sa.JSON(), nullable=True),
        sa.Column('before', sa.JSON(), nullable=True),
        sa.Column('summary', sa.Text(), nullable=True),
        sa.Column('status', sa.String(length=16), nullable=True),
        sa.Column('author', sa.String(length=191), nullable=True),
        sa.Column('author_key', sa.String(length=255), nullable=True),
        sa.Column('reviewer', sa.String(length=191), nullable=True),
        sa.Column('review_note', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('reviewed_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['policy_id'], ['approval_policies.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('policy_change_requests', schema=None) as b:
        b.create_index(b.f('ix_policy_change_requests_status'), ['status'], unique=False)
        b.create_index(b.f('ix_policy_change_requests_created_at'), ['created_at'], unique=False)

    # -- new columns ---------------------------------------------------------
    with op.batch_alter_table('users', schema=None) as b:
        b.add_column(sa.Column('notify_prefs', sa.JSON(), nullable=True))
    with op.batch_alter_table('approval_policies', schema=None) as b:
        b.add_column(sa.Column('sla_hours', sa.Integer(), nullable=True))
    with op.batch_alter_table('approval_runs', schema=None) as b:
        b.add_column(sa.Column('sla_hours', sa.Integer(), nullable=True))
        b.add_column(sa.Column('sla_breached', sa.Boolean(), nullable=True))
        b.add_column(sa.Column('payload_hash', sa.String(length=64), nullable=True))
        b.add_column(sa.Column('reapproved_count', sa.Integer(), nullable=True))


def downgrade():
    with op.batch_alter_table('approval_runs', schema=None) as b:
        b.drop_column('reapproved_count')
        b.drop_column('payload_hash')
        b.drop_column('sla_breached')
        b.drop_column('sla_hours')
    with op.batch_alter_table('approval_policies', schema=None) as b:
        b.drop_column('sla_hours')
    with op.batch_alter_table('users', schema=None) as b:
        b.drop_column('notify_prefs')

    with op.batch_alter_table('policy_change_requests', schema=None) as b:
        b.drop_index(b.f('ix_policy_change_requests_created_at'))
        b.drop_index(b.f('ix_policy_change_requests_status'))
    op.drop_table('policy_change_requests')
    with op.batch_alter_table('freeze_windows', schema=None) as b:
        b.drop_index(b.f('ix_freeze_windows_ends_at'))
        b.drop_index(b.f('ix_freeze_windows_starts_at'))
    op.drop_table('freeze_windows')
    with op.batch_alter_table('password_resets', schema=None) as b:
        b.drop_index(b.f('ix_password_resets_user_id'))
        b.drop_index(b.f('ix_password_resets_token_hash'))
    op.drop_table('password_resets')
    with op.batch_alter_table('settings', schema=None) as b:
        b.drop_index(b.f('ix_settings_key'))
    op.drop_table('settings')
