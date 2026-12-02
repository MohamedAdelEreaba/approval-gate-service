"""Service-owned RBAC: roles carry permissions, groups hand roles out in bulk.

The contract these pin down:
  * capability comes from permissions, never from a role's name;
  * the four built-in roles are strictly separated — none can do another's job;
  * a group grants nothing by itself, only the roles attached to it;
  * Keycloak feeds group membership and never silently confers capability.
"""
import pytest
from conftest import (R_APPROVER_ADMIN, R_AUDITOR, R_POLICY_ADMIN, R_SEC,
                      R_USER_ADMIN, make_role, make_user)

from app import permissions as perms
from app.config import settings
from app.models import SRC_KEYCLOAK, SRC_LOCAL, Group
from app.rbac import (add_member, assign_role, attach_role_to_group, get_group,
                      get_role, holders_of, list_roles, sync_keycloak_groups,
                      would_orphan_user_admin)
from app.security import upsert_from_claims


# ---- capability comes from permissions -------------------------------------
def test_capability_is_the_union_of_role_permissions(db):
    user = make_user(db, "u", [R_POLICY_ADMIN])
    assert user.has(perms.POLICY_MANAGE)
    assert not user.has(perms.USER_MANAGE)

    assign_role(db, user, make_role(db, R_AUDITOR), source=SRC_LOCAL)
    db.commit()
    db.refresh(user)
    # Holding two roles is additive — and only additive.
    assert user.has(perms.POLICY_MANAGE) and user.has(perms.AUDIT_VIEW)
    assert not user.has(perms.RUN_APPROVE)


def test_a_user_with_no_roles_can_do_nothing(db):
    nobody = make_user(db, "nobody", [])
    assert nobody.permissions() == set()
    assert nobody.role == "no role"
    for permission in perms.ALL:
        assert not nobody.has(permission)


def test_editing_a_role_changes_capability_immediately(db):
    """Roles are data, so who-can-do-what is reconfigurable without a deploy."""
    user = make_user(db, "u", ["release-captain"])
    assert not user.has(perms.RUN_CANCEL)

    role = get_role(db, "release-captain")
    role.permissions = [*role.permissions, perms.RUN_CANCEL]
    db.commit()
    db.refresh(user)
    assert user.has(perms.RUN_CANCEL)


def test_unknown_permissions_are_dropped_not_stored(db):
    """A typo must never become a permission nobody can grant or revoke."""
    assert perms.clean(["policy.manage", "policy.mangae", ""]) == [perms.POLICY_MANAGE]


# ---- the built-in roles are strictly separated -----------------------------
@pytest.mark.parametrize("role_key,allowed,denied", [
    (R_USER_ADMIN,
     [perms.USER_MANAGE, perms.ROLE_MANAGE, perms.GROUP_MANAGE],
     [perms.POLICY_MANAGE, perms.RUN_APPROVE, perms.RUN_CANCEL, perms.QUEUE_VIEW]),
    (R_POLICY_ADMIN,
     [perms.POLICY_MANAGE],
     [perms.USER_MANAGE, perms.RUN_APPROVE, perms.RUN_CANCEL, perms.QUEUE_VIEW]),
    (R_APPROVER_ADMIN,
     [perms.QUEUE_VIEW, perms.RUN_VIEW_ALL, perms.RUN_CANCEL, perms.RUN_RETRY_ANY],
     [perms.RUN_APPROVE, perms.POLICY_MANAGE, perms.USER_MANAGE]),
    (R_AUDITOR,
     [perms.QUEUE_VIEW, perms.RUN_VIEW_ALL, perms.AUDIT_VIEW, perms.DASHBOARD_VIEW],
     [perms.RUN_APPROVE, perms.RUN_CANCEL, perms.RUN_RETRY_ANY,
      perms.POLICY_MANAGE, perms.USER_MANAGE]),
])
def test_built_in_role_boundaries(db, role_key, allowed, denied):
    user = make_user(db, f"u-{role_key}", [role_key])
    for permission in allowed:
        assert user.has(permission), f"{role_key} should hold {permission}"
    for permission in denied:
        assert not user.has(permission), f"{role_key} must NOT hold {permission}"


def test_only_the_named_role_can_clear_its_stage(db):
    approver = make_user(db, "sec", [R_SEC])
    assert approver.holds_role(R_SEC)
    for other in (R_USER_ADMIN, R_POLICY_ADMIN, R_APPROVER_ADMIN, R_AUDITOR):
        assert not make_user(db, f"x-{other}", [other]).holds_role(R_SEC)


# ---- groups hand out roles -------------------------------------------------
def test_a_group_grants_only_the_roles_attached_to_it(db):
    user = make_user(db, "member", [])
    group = Group(key="platform-team", name="Platform")
    db.add(group)
    db.flush()
    add_member(db, user, group, source=SRC_LOCAL)
    db.commit()
    db.refresh(user)

    # In the group, but it confers nothing yet.
    assert user.group_list() == ["platform-team"]
    assert user.permissions() == set()

    attach_role_to_group(db, group, make_role(db, R_POLICY_ADMIN))
    db.commit()
    db.refresh(user)
    assert user.has(perms.POLICY_MANAGE)
    assert R_POLICY_ADMIN in user.role_list()


def test_group_and_direct_roles_combine(db):
    user = make_user(db, "both", [R_AUDITOR])
    group = Group(key="oncall", name="On call")
    db.add(group)
    db.flush()
    add_member(db, user, group, source=SRC_LOCAL)
    attach_role_to_group(db, group, make_role(db, R_APPROVER_ADMIN))
    db.commit()
    db.refresh(user)

    assert set(user.role_list()) == {R_AUDITOR, R_APPROVER_ADMIN}
    assert user.has(perms.AUDIT_VIEW) and user.has(perms.RUN_CANCEL)


# ---- Keycloak feeds groups, never capability -------------------------------
def _claims(sub, username, groups):
    return {"sub": sub, "preferred_username": username, "email": f"{username}@x",
            "name": username.title(), "groups": groups}


def test_keycloak_login_creates_groups_that_grant_nothing(db):
    """A synced group must not silently confer capability — an administrator
    still has to attach a role to it."""
    user = upsert_from_claims(db, _claims("s1", "kcuser", ["platform-admins"]))
    assert user.group_list() == ["platform-admins"]
    assert user.permissions() == set()
    assert get_group(db, "platform-admins").source == SRC_KEYCLOAK


def test_keycloak_sync_refreshes_membership_but_keeps_local_grants(db):
    user = upsert_from_claims(db, _claims("s2", "kc2", ["team-a"]))
    local = Group(key="local-only", name="Local only")
    db.add(local)
    db.flush()
    add_member(db, user, local, source=SRC_LOCAL, added_by="admin")
    db.commit()

    # A later login drops team-a but must not touch the locally-granted group.
    sync_keycloak_groups(db, user, ["team-b"])
    db.commit()
    db.refresh(user)
    assert set(user.group_list()) == {"team-b", "local-only"}


def test_keycloak_owned_mode_takes_full_ownership(db, monkeypatch):
    user = upsert_from_claims(db, _claims("s3", "kc3", ["team-a"]))
    local = Group(key="local-only-2", name="Local only")
    db.add(local)
    db.flush()
    add_member(db, user, local, source=SRC_LOCAL, added_by="admin")
    db.commit()

    monkeypatch.setattr(settings, "KEYCLOAK_GROUP_SYNC", "owned")
    sync_keycloak_groups(db, user, ["team-b"])
    db.commit()
    db.refresh(user)
    assert user.group_list() == ["team-b"]       # local grant removed too


def test_keycloak_ignore_mode_applies_nothing(db, monkeypatch):
    monkeypatch.setattr(settings, "KEYCLOAK_GROUP_SYNC", "ignore")
    user = upsert_from_claims(db, _claims("s4", "kc4", ["team-a"]))
    assert user.group_list() == []


# ---- guard rails -----------------------------------------------------------
def test_holders_of_finds_people_however_they_got_the_permission(db):
    make_user(db, "direct", [R_USER_ADMIN])
    viagroup = make_user(db, "viagroup", [])
    group = Group(key="admins-team", name="Admins")
    db.add(group)
    db.flush()
    add_member(db, viagroup, group, source=SRC_LOCAL)
    attach_role_to_group(db, group, make_role(db, R_USER_ADMIN))
    db.commit()

    names = {u.username for u in holders_of(db, perms.USER_MANAGE)}
    assert {"direct", "viagroup"} <= names


def test_orphan_check_spots_an_install_with_no_user_admin(db):
    make_user(db, "onlyapprover", [R_SEC])
    assert would_orphan_user_admin(db) is True

    make_user(db, "admin", [R_USER_ADMIN])
    assert would_orphan_user_admin(db) is False


def test_an_inactive_user_does_not_count_as_an_administrator(db):
    admin = make_user(db, "admin", [R_USER_ADMIN])
    assert would_orphan_user_admin(db) is False
    admin.is_active = False
    db.commit()
    assert would_orphan_user_admin(db) is True


def test_system_roles_are_flagged(db):
    from app.seed import _seed_system_roles
    _seed_system_roles(db)
    by_key = {r.key: r for r in list_roles(db)}
    for key, _n, _d, _p in perms.SYSTEM_ROLES:
        assert by_key[key].is_system is True
