"""roles and permissions

Turns the old flag-based groups into first-class roles that carry permissions,
and re-introduces `groups` as plain collections of people that hand roles out in
bulk.

The data migration preserves every existing assignment:
  * each old group becomes a role;
  * its `grants_*` flags become the equivalent permission list, and a group with
    no flags becomes an approver role (it was named by a stage);
  * `user_groups` rows become `user_roles` rows;
  * `policy_stages.approver_group` / `run_stages.approver_group` are renamed to
    `approver_role` — the values already are role keys.

Revision ID: c1a4f7e2b930
Revises: de9d6637bc4f
Create Date: 2026-07-24 15:20:00.000000
"""
import json

import sqlalchemy as sa
from alembic import op
from sqlalchemy.sql import table, column

revision = "c1a4f7e2b930"
down_revision = "de9d6637bc4f"
branch_labels = None
depends_on = None

# Kept literal rather than imported: a migration must describe the schema as it
# was at this revision, even if app/permissions.py changes later.
QUEUE_VIEW = "queue.view"
RUN_VIEW_ALL = "run.view_all"
RUN_APPROVE = "run.approve"
RUN_CANCEL = "run.cancel"
RUN_RETRY_ANY = "run.callback.retry"
RUN_RETRY_OWN = "run.callback.retry.own"
POLICY_MANAGE = "policy.manage"
USER_MANAGE = "user.manage"
ROLE_MANAGE = "role.manage"
GROUP_MANAGE = "group.manage"
AUDIT_VIEW = "audit.view"
DASHBOARD_VIEW = "dashboard.view"
DELEGATION_USE = "delegation.use"

APPROVER_PRESET = [QUEUE_VIEW, RUN_APPROVE, RUN_RETRY_OWN, DELEGATION_USE]


def upgrade():
    bind = op.get_bind()

    # ---- roles ------------------------------------------------------------
    op.create_table(
        "roles",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("key", sa.String(length=191), nullable=False),
        sa.Column("name", sa.String(length=191), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=True),
        sa.Column("is_system", sa.Boolean(), nullable=True),
        sa.Column("permissions", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.Column("updated_by", sa.String(length=191), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_roles_key"), "roles", ["key"], unique=True)

    op.create_table(
        "user_roles",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("role_id", sa.Integer(), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=True),
        sa.Column("added_by", sa.String(length=191), nullable=True),
        sa.Column("added_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["role_id"], ["roles.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "role_id", name="uq_user_role"),
    )
    op.create_index(op.f("ix_user_roles_role_id"), "user_roles", ["role_id"])
    op.create_index(op.f("ix_user_roles_user_id"), "user_roles", ["user_id"])

    # ---- carry the old groups over as roles --------------------------------
    old_groups = bind.execute(sa.text(
        "SELECT id, key, name, description, source, grants_admin, "
        "grants_superadmin, grants_auditor FROM groups")).fetchall()

    roles_t = table(
        "roles",
        column("id", sa.Integer), column("key", sa.String),
        column("name", sa.String), column("description", sa.Text),
        column("source", sa.String), column("is_system", sa.Boolean),
        column("permissions", sa.JSON),
    )
    group_to_role = {}
    for row in old_groups:
        gid, key, name, description, source, g_admin, g_super, g_audit = row
        permissions = []
        if g_super:
            permissions += [USER_MANAGE, ROLE_MANAGE, GROUP_MANAGE]
        if g_admin:
            # The old "admin" bundled policy authoring with queue operations and
            # approving everything. Approval is deliberately NOT carried over:
            # it now comes only from being named on a stage.
            permissions += [POLICY_MANAGE, QUEUE_VIEW, RUN_VIEW_ALL, RUN_CANCEL,
                            RUN_RETRY_ANY, DASHBOARD_VIEW, AUDIT_VIEW]
        if g_audit:
            permissions += [QUEUE_VIEW, RUN_VIEW_ALL, DASHBOARD_VIEW, AUDIT_VIEW]
        if not permissions:
            permissions = list(APPROVER_PRESET)   # a plain approver group
        op.bulk_insert(roles_t, [{
            "id": gid, "key": key, "name": name, "description": description,
            "source": source, "is_system": False,
            "permissions": sorted(set(permissions)),
        }])
        group_to_role[gid] = gid

    # Memberships become direct role assignments (ids are preserved above).
    bind.execute(sa.text(
        "INSERT INTO user_roles (user_id, role_id, source, added_by, added_at) "
        "SELECT user_id, group_id, source, added_by, added_at FROM user_groups"))

    # ---- old membership + group tables go ----------------------------------
    op.drop_table("user_groups")
    op.drop_table("groups")

    # ---- groups, reborn as collections of people ---------------------------
    op.create_table(
        "groups",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("key", sa.String(length=191), nullable=False),
        sa.Column("name", sa.String(length=191), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.Column("updated_by", sa.String(length=191), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_groups_key"), "groups", ["key"], unique=True)

    op.create_table(
        "group_members",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("group_id", sa.Integer(), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=True),
        sa.Column("added_by", sa.String(length=191), nullable=True),
        sa.Column("added_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["group_id"], ["groups.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "group_id", name="uq_group_member"),
    )
    op.create_index(op.f("ix_group_members_group_id"), "group_members", ["group_id"])
    op.create_index(op.f("ix_group_members_user_id"), "group_members", ["user_id"])

    op.create_table(
        "group_roles",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("group_id", sa.Integer(), nullable=True),
        sa.Column("role_id", sa.Integer(), nullable=True),
        sa.Column("added_by", sa.String(length=191), nullable=True),
        sa.Column("added_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["group_id"], ["groups.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["role_id"], ["roles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("group_id", "role_id", name="uq_group_role"),
    )
    op.create_index(op.f("ix_group_roles_group_id"), "group_roles", ["group_id"])
    op.create_index(op.f("ix_group_roles_role_id"), "group_roles", ["role_id"])

    # ---- stages now name a role -------------------------------------------
    with op.batch_alter_table("policy_stages") as batch:
        batch.alter_column("approver_group", new_column_name="approver_role",
                           existing_type=sa.String(length=191))
    with op.batch_alter_table("run_stages") as batch:
        batch.alter_column("approver_group", new_column_name="approver_role",
                           existing_type=sa.String(length=191))


def downgrade():
    with op.batch_alter_table("run_stages") as batch:
        batch.alter_column("approver_role", new_column_name="approver_group",
                           existing_type=sa.String(length=191))
    with op.batch_alter_table("policy_stages") as batch:
        batch.alter_column("approver_role", new_column_name="approver_group",
                           existing_type=sa.String(length=191))

    op.drop_table("group_roles")
    op.drop_table("group_members")
    op.drop_index(op.f("ix_groups_key"), table_name="groups")
    op.drop_table("groups")

    # Rebuild the flag-based groups from the roles' permissions.
    op.create_table(
        "groups",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("key", sa.String(length=191), nullable=False),
        sa.Column("name", sa.String(length=191), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=True),
        sa.Column("grants_admin", sa.Boolean(), nullable=True),
        sa.Column("grants_superadmin", sa.Boolean(), nullable=True),
        sa.Column("grants_auditor", sa.Boolean(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.Column("updated_by", sa.String(length=191), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_groups_key"), "groups", ["key"], unique=True)
    op.create_table(
        "user_groups",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("group_id", sa.Integer(), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=True),
        sa.Column("added_by", sa.String(length=191), nullable=True),
        sa.Column("added_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["group_id"], ["groups.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "group_id", name="uq_user_group"),
    )

    bind = op.get_bind()
    for rid, key, name, description, source, permissions in bind.execute(sa.text(
            "SELECT id, key, name, description, source, permissions FROM roles")):
        # A raw text() query returns the JSON column verbatim, so decode it —
        # iterating the string would compare single characters and silently
        # clear every flag.
        if isinstance(permissions, str):
            permissions = json.loads(permissions or "[]")
        held = set(permissions or [])
        bind.execute(
            sa.text("INSERT INTO groups (id, key, name, description, source, "
                    "grants_admin, grants_superadmin, grants_auditor) VALUES "
                    "(:i, :k, :n, :d, :s, :ga, :gs, :gu)"),
            {"i": rid, "k": key, "n": name, "d": description, "s": source,
             "ga": POLICY_MANAGE in held, "gs": USER_MANAGE in held,
             "gu": AUDIT_VIEW in held and POLICY_MANAGE not in held})
    bind.execute(sa.text(
        "INSERT INTO user_groups (user_id, group_id, source, added_by, added_at) "
        "SELECT user_id, role_id, source, added_by, added_at FROM user_roles"))

    op.drop_table("user_roles")
    op.drop_index(op.f("ix_roles_key"), table_name="roles")
    op.drop_table("roles")
