"""Roles, groups, assignments and the Keycloak → service sync.

The service owns RBAC. A **role** carries permissions and is what a policy stage
names as its approver pool; a **group** is a collection of people that hands its
roles to every member. A user's capability is the union of the permissions on
every role they hold, directly or through a group.

Keycloak, when enabled, feeds *group* membership on login. It never overrides an
assignment an administrator made locally — every assignment records its `source`.
"""
import logging

from sqlalchemy import select

from . import permissions as perms
from .config import settings
from .models import (SRC_KEYCLOAK, SRC_LOCAL, SRC_SYSTEM, Group, GroupMember,
                     GroupRole, Role, User, UserRole)
from .util import normalize_group, utcnow

log = logging.getLogger("approval.rbac")


def role_key(raw: str) -> str:
    """Canonical stored form of a role or group key (lowercased, slashes trimmed)."""
    return normalize_group(raw)


# Kept as an alias: group keys normalize identically.
group_key = role_key


# ---- roles -----------------------------------------------------------------
def get_role(db, key: str):
    return db.execute(
        select(Role).where(Role.key == role_key(key))).scalar_one_or_none()


def list_roles(db):
    return db.execute(select(Role).order_by(Role.key)).scalars().all()


def get_or_create_role(db, key: str, *, source=SRC_LOCAL, name="",
                       permissions=None, updated_by="") -> Role:
    canon = role_key(key)
    role = get_role(db, canon)
    if role:
        return role
    role = Role(key=canon, name=name or canon.rsplit("/", 1)[-1], source=source,
                permissions=perms.clean(permissions or []), updated_by=updated_by)
    db.add(role)
    db.flush()
    return role


def ensure_role_seed(db, key, *, name, description="", permissions=None,
                     source=SRC_SYSTEM, is_system=False) -> Role:
    """Idempotently create a managed role (used by the seeder and tests)."""
    role = get_role(db, key)
    if role:
        return role
    role = Role(key=role_key(key), name=name, description=description,
                source=source, is_system=is_system,
                permissions=perms.clean(permissions or []), updated_by="seed")
    db.add(role)
    db.flush()
    return role


def _assignment(db, user, role):
    return db.execute(
        select(UserRole).where(UserRole.user_id == user.id,
                               UserRole.role_id == role.id)).scalar_one_or_none()


def assign_role(db, user, role, *, source=SRC_LOCAL, added_by="") -> bool:
    """Give a user a role directly. Returns True if it created the row."""
    if _assignment(db, user, role):
        return False
    db.add(UserRole(user_id=user.id, role_id=role.id, source=source,
                    added_by=added_by, added_at=utcnow()))
    db.flush()
    return True


def revoke_role(db, user, role) -> bool:
    existing = _assignment(db, user, role)
    if not existing:
        return False
    db.delete(existing)
    db.flush()
    return True


# ---- groups ----------------------------------------------------------------
def get_group(db, key: str):
    return db.execute(
        select(Group).where(Group.key == group_key(key))).scalar_one_or_none()


def list_groups(db):
    return db.execute(select(Group).order_by(Group.key)).scalars().all()


def get_or_create_group(db, key: str, *, source=SRC_LOCAL, name="",
                        updated_by="") -> Group:
    canon = group_key(key)
    group = get_group(db, canon)
    if group:
        return group
    group = Group(key=canon, name=name or canon.rsplit("/", 1)[-1],
                  source=source, updated_by=updated_by)
    db.add(group)
    db.flush()
    return group


def _membership(db, user, group):
    return db.execute(
        select(GroupMember).where(GroupMember.user_id == user.id,
                                  GroupMember.group_id == group.id)).scalar_one_or_none()


def add_member(db, user, group, *, source=SRC_LOCAL, added_by="") -> bool:
    if _membership(db, user, group):
        return False
    db.add(GroupMember(user_id=user.id, group_id=group.id, source=source,
                       added_by=added_by, added_at=utcnow()))
    db.flush()
    return True


def remove_member(db, user, group) -> bool:
    existing = _membership(db, user, group)
    if not existing:
        return False
    db.delete(existing)
    db.flush()
    return True


def attach_role_to_group(db, group, role, *, added_by="") -> bool:
    existing = db.execute(
        select(GroupRole).where(GroupRole.group_id == group.id,
                                GroupRole.role_id == role.id)).scalar_one_or_none()
    if existing:
        return False
    db.add(GroupRole(group_id=group.id, role_id=role.id, added_by=added_by,
                     added_at=utcnow()))
    db.flush()
    return True


def detach_role_from_group(db, group, role) -> bool:
    existing = db.execute(
        select(GroupRole).where(GroupRole.group_id == group.id,
                                GroupRole.role_id == role.id)).scalar_one_or_none()
    if not existing:
        return False
    db.delete(existing)
    db.flush()
    return True


# ---- guard rails -----------------------------------------------------------
def holders_of(db, permission: str):
    """Every active user who holds `permission`, however they got it."""
    users = db.execute(select(User).where(User.is_active.is_(True))).scalars().all()
    return [u for u in users if u.has(permission)]


def would_orphan_user_admin(db) -> bool:
    """True when nobody active would still be able to manage users.

    Called after a change has been flushed but before it is committed, so the
    caller can roll back rather than lock everyone out of administration.
    """
    return not holders_of(db, perms.USER_MANAGE)


# ---- Keycloak sync ---------------------------------------------------------
def sync_keycloak_groups(db, user, raw_group_names) -> None:
    """Reconcile a Keycloak user's GROUP membership from their token.

    Keycloak groups map to service groups, never directly to roles: what a group
    confers is decided here, by attaching roles to it. A freshly synced group
    therefore grants nothing until an administrator gives it a role — which is
    the safe default.

    Controlled by KEYCLOAK_GROUP_SYNC:
      sync   token groups become the user's keycloak-sourced membership;
             locally-assigned membership is left intact.
      owned  membership becomes exactly the token's groups.
      ignore token groups are not applied at all.
    """
    mode = settings.KEYCLOAK_GROUP_SYNC
    if mode == "ignore":
        return

    wanted = {group_key(n) for n in (raw_group_names or []) if group_key(n)}
    for key in wanted:
        get_or_create_group(db, key, source=SRC_KEYCLOAK, updated_by="keycloak-sync")

    current = list(user.group_memberships)
    current_by_key = {m.group.key: m for m in current if m.group}

    if mode == "owned":
        for m in current:
            if not m.group or m.group.key not in wanted:
                db.delete(m)
        for key in wanted:
            if key not in current_by_key:
                add_member(db, user, get_group(db, key), source=SRC_KEYCLOAK,
                           added_by="keycloak-sync")
        db.flush()
        return

    # mode == "sync": refresh only the keycloak-sourced set; leave local grants.
    for m in current:
        if m.source == SRC_KEYCLOAK and (not m.group or m.group.key not in wanted):
            db.delete(m)
    for key in wanted:
        if key not in current_by_key:
            add_member(db, user, get_group(db, key), source=SRC_KEYCLOAK,
                       added_by="keycloak-sync")
    db.flush()


def sync_all_from_keycloak(db) -> tuple[bool, str]:
    """Pull every group and user from Keycloak up-front (bulk provisioning).

    Uses the OIDC client's service-account (client_credentials) token to call the
    realm-management admin API. Groups become source=keycloak; users become
    keycloak accounts (no local password) with their membership synced. Requires
    the client to have serviceAccountsEnabled and the realm-management roles
    view-users / view-groups (query-groups).
    """
    import httpx

    from .oidc import client as oidc_client

    if not settings.keycloak_enabled:
        return False, "Keycloak is not enabled."
    try:
        meta = oidc_client.metadata()
        with httpx.Client(timeout=15.0, verify=settings.ADO_VERIFY_SSL) as c:
            tok = c.post(meta["token_endpoint"], data={
                "grant_type": "client_credentials",
                "client_id": settings.OIDC_CLIENT_ID,
                "client_secret": settings.OIDC_CLIENT_SECRET,
            })
            if tok.status_code >= 300:
                return False, ("Bulk sync needs the client's service account "
                               f"(client_credentials failed: HTTP {tok.status_code}).")
            access = tok.json()["access_token"]
            admin = settings.OIDC_ISSUER.replace("/realms/", "/admin/realms/")
            hdr = {"Authorization": f"Bearer {access}"}

            groups = c.get(f"{admin}/groups", headers=hdr, params={"max": 1000})
            groups.raise_for_status()
            users = c.get(f"{admin}/users", headers=hdr, params={"max": 5000})
            users.raise_for_status()

            n_groups = 0
            for g in _flatten_kc_groups(groups.json()):
                get_or_create_group(db, g, source=SRC_KEYCLOAK, updated_by="bulk-sync")
                n_groups += 1

            n_users = 0
            for u in users.json():
                uid = u.get("id")
                username = u.get("username") or u.get("email") or uid
                if not username:
                    continue
                user = db.execute(select(User).where(User.subject == uid)).scalar_one_or_none() \
                    or db.execute(select(User).where(User.username == username)).scalar_one_or_none()
                if user is None:
                    user = User(username=username)
                    db.add(user)
                user.subject = uid or user.subject
                user.username = username
                user.display_name = (f"{u.get('firstName','')} {u.get('lastName','')}".strip()
                                     or username)
                user.email = u.get("email") or ""
                user.auth_source = SRC_KEYCLOAK
                user.is_active = u.get("enabled", True)
                db.flush()
                gr = c.get(f"{admin}/users/{uid}/groups", headers=hdr)
                if gr.status_code < 300:
                    names = [g.get("name") or g.get("path", "") for g in gr.json()]
                    sync_keycloak_groups(db, user, names)
                n_users += 1

        db.commit()
        return True, (f"Synced {n_groups} group(s) and {n_users} user(s) from Keycloak. "
                      "Attach roles to the new groups to grant them anything.")
    except httpx.HTTPError as exc:
        db.rollback()
        return False, f"Bulk sync failed: {exc}"
    except Exception as exc:                        # be forgiving about API shape
        db.rollback()
        log.warning("bulk sync error: %s", exc)
        return False, f"Bulk sync error: {exc}"


def _flatten_kc_groups(groups):
    """Keycloak groups are a tree; yield every group name (leaf and parents)."""
    for g in groups or []:
        name = g.get("name") or g.get("path", "").rsplit("/", 1)[-1]
        if name:
            yield name
        yield from _flatten_kc_groups(g.get("subGroups") or [])
