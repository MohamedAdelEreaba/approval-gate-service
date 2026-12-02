"""Backup / restore engine + bulk identity import-export.

Each section (roles, groups, users, policies, settings, translations, freezes)
has a serializer and an importer. The same functions power:
  * per-entity bulk import/export on the Roles/Groups/Users screens, and
  * the Backup & Restore screen, which bundles any chosen sections into one file.

Restore applies sections in dependency order (roles → groups → users → …) so that
references resolve. `replace=True` overwrites/prunes to match the file; the default
(merge) only adds/updates. Secrets are excluded from exports unless explicitly
requested, so a backup file doesn't casually carry credentials.
"""
import secrets
from datetime import datetime

from sqlalchemy import select

from . import permissions as perms
from . import settings_store
from .models import (SRC_LOCAL, ApprovalPolicy, FreezeWindow, Group, Locale,
                     PolicyStage, Role, Translation, User)
from .rbac import (add_member, assign_role, attach_role_to_group,
                   detach_role_from_group, get_group, get_or_create_group,
                   get_role, remove_member, revoke_role, role_key)
from .security import hash_password
from .util import utcnow

SECTIONS = ["roles", "groups", "users", "policies", "settings", "translations", "freezes"]

# Permission that guards each section on its own (the whole bundle needs system.backup).
SECTION_PERM = {
    "roles": perms.ROLE_MANAGE, "groups": perms.GROUP_MANAGE, "users": perms.USER_MANAGE,
    "policies": perms.POLICY_MANAGE, "settings": perms.SETTINGS_MANAGE,
    "translations": perms.I18N_MANAGE, "freezes": perms.FREEZE_MANAGE,
}

# Restore order so referenced things exist first.
_IMPORT_ORDER = ["roles", "groups", "users", "policies", "translations", "settings", "freezes"]


def _parse_dt(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


# ============================================================== roles
def export_roles(db, **_):
    rows = db.execute(select(Role).order_by(Role.key)).scalars().all()
    return [{"key": r.key, "name": r.name, "description": r.description,
             "isSystem": r.is_system, "permissions": list(r.permissions or [])} for r in rows]


def import_roles(db, data, replace, actor):
    created = updated = skipped = 0
    for e in data or []:
        key = role_key(e.get("key") or "")
        if not key:
            skipped += 1
            continue
        role = get_role(db, key)
        if role and not replace:
            skipped += 1
            continue
        if role is None:
            role = Role(key=key, source=SRC_LOCAL)
            db.add(role)
            created += 1
        else:
            updated += 1
        role.name = e.get("name") or role.name or key
        role.description = e.get("description") or ""
        role.permissions = perms.clean(e.get("permissions") or [])
        role.updated_by = actor
    db.flush()
    return {"created": created, "updated": updated, "skipped": skipped}


# ============================================================== groups
def export_groups(db, **_):
    rows = db.execute(select(Group).order_by(Group.key)).scalars().all()
    return [{"key": g.key, "name": g.name, "description": g.description,
             "roles": [lnk.role.key for lnk in g.role_links if lnk.role]} for g in rows]


def import_groups(db, data, replace, actor):
    created = updated = skipped = 0
    for e in data or []:
        key = (e.get("key") or "").strip().lower()
        if not key:
            skipped += 1
            continue
        existing = get_group(db, key)
        if existing and not replace:
            skipped += 1
            continue
        group = existing or get_or_create_group(
            db, key, name=e.get("name") or key, description=e.get("description") or "",
            source=SRC_LOCAL)
        if existing:
            group.name = e.get("name") or group.name
            group.description = e.get("description") or ""
            updated += 1
        else:
            created += 1
        wanted = [role_key(rk) for rk in (e.get("roles") or [])]
        if replace:
            for lnk in list(group.role_links):
                if lnk.role:
                    detach_role_from_group(db, group, lnk.role)
        for rk in wanted:
            r = get_role(db, rk)
            if r:
                attach_role_to_group(db, group, r, added_by=actor)
    db.flush()
    return {"created": created, "updated": updated, "skipped": skipped}


# ============================================================== users
def export_users(db, include_secrets=False, **_):
    rows = db.execute(select(User).order_by(User.username)).scalars().all()
    out = []
    for u in rows:
        item = {"username": u.username, "displayName": u.display_name, "email": u.email,
                "authSource": u.auth_source, "isActive": u.is_active,
                "roles": [a.role.key for a in u.role_assignments if a.role],
                "groups": [m.group.key for m in u.group_memberships if m.group]}
        if include_secrets and u.password_hash:
            item["passwordHash"] = u.password_hash
        out.append(item)
    return out


def import_users(db, data, replace, actor):
    created = updated = skipped = 0
    for e in data or []:
        username = (e.get("username") or "").strip()
        if not username:
            skipped += 1
            continue
        user = db.execute(select(User).where(User.username == username)).scalar_one_or_none()
        if user and not replace:
            skipped += 1
            continue
        if user is None:
            user = User(username=username, auth_source=e.get("authSource") or SRC_LOCAL,
                        is_active=True)
            db.add(user)
            db.flush()
            created += 1
            if e.get("passwordHash"):
                user.password_hash = e["passwordHash"]
            elif e.get("password"):
                user.password_hash = hash_password(str(e["password"]))
            elif user.auth_source == SRC_LOCAL:
                # No password supplied for a new local account — set a random one so
                # the account exists but must go through forgot-password to sign in.
                user.password_hash = hash_password(secrets.token_urlsafe(24))
        else:
            updated += 1
            if e.get("passwordHash"):
                user.password_hash = e["passwordHash"]
            elif e.get("password"):
                user.password_hash = hash_password(str(e["password"]))
        user.display_name = e.get("displayName") or user.display_name or username
        if "email" in e:
            user.email = e.get("email") or ""
        if "isActive" in e:
            user.is_active = bool(e.get("isActive"))

        wanted_roles = {role_key(rk) for rk in (e.get("roles") or [])}
        if replace:
            for a in list(user.role_assignments):
                if a.source == SRC_LOCAL and a.role and a.role.key not in wanted_roles:
                    revoke_role(db, user, a.role)
        for rk in wanted_roles:
            r = get_role(db, rk)
            if r:
                assign_role(db, user, r, source=SRC_LOCAL, added_by=actor)

        wanted_groups = {(gk or "").strip().lower() for gk in (e.get("groups") or [])}
        if replace:
            for m in list(user.group_memberships):
                if m.source == SRC_LOCAL and m.group and m.group.key not in wanted_groups:
                    remove_member(db, user, m.group)
        for gk in wanted_groups:
            g = get_group(db, gk)
            if g:
                add_member(db, user, g, source=SRC_LOCAL, added_by=actor)
    db.flush()
    return {"created": created, "updated": updated, "skipped": skipped}


# ============================================================== policies
def export_policies(db, **_):
    from .api_admin import _policy_dto
    rows = db.execute(select(ApprovalPolicy).order_by(ApprovalPolicy.key)).scalars().all()
    return [_policy_dto(p) for p in rows]


def import_policies(db, data, replace, actor):
    from .api_admin import PolicyIn, _apply, _slug
    created = updated = skipped = 0

    class _Actor:                              # _apply only reads .label()
        def label(self):
            return actor
    who = _Actor()

    for raw in data or []:
        key = _slug(raw.get("key") or raw.get("name") or "")
        if not key:
            skipped += 1
            continue
        existing = db.execute(
            select(ApprovalPolicy).where(ApprovalPolicy.key == key)).scalar_one_or_none()
        if existing and not replace:
            skipped += 1
            continue
        pin = PolicyIn(**{k: v for k, v in raw.items() if k in PolicyIn.model_fields})
        p = existing or ApprovalPolicy(key=key)
        _apply(p, pin, who)
        if not existing:
            db.add(p)
            db.flush()
            created += 1
        else:
            updated += 1
        if raw.get("stages") is not None:
            for s in list(p.stages):
                db.delete(s)
            db.flush()
            for i, s in enumerate(raw.get("stages") or [], start=1):
                p.stages.append(PolicyStage(
                    order_index=i, name=(s.get("name") or f"Stage {i}"),
                    approver_role=role_key(s.get("approverRole") or ""),
                    min_approvals=max(1, int(s.get("minApprovals") or 1)),
                    instructions=s.get("instructions") or ""))
            db.flush()
    return {"created": created, "updated": updated, "skipped": skipped}


# ============================================================== settings
def export_settings(db, include_secrets=False, **_):
    out = []
    for item in settings_store.catalogue(db):
        if item["type"] == "secret":
            if include_secrets and settings_store.is_set(db, item["key"]):
                out.append({"key": item["key"], "value": settings_store.get(db, item["key"])})
        else:
            out.append({"key": item["key"], "value": item["value"]})
    return out


def import_settings(db, data, replace, actor):
    n = 0
    for e in data or []:
        try:
            settings_store.set(db, e["key"], e.get("value"), actor=actor)
            n += 1
        except (KeyError, TypeError):
            pass
    return {"updated": n}


# ============================================================== translations
def export_translations(db, **_):
    locales = db.execute(
        select(Locale).order_by(Locale.sort_order, Locale.code)).scalars().all()
    return {
        "locales": [{"code": lo.code, "name": lo.name, "dir": lo.dir,
                     "enabled": lo.enabled, "isDefault": lo.is_default} for lo in locales],
        "messages": {lo.code: {t.key: t.value for t in lo.translations} for lo in locales},
    }


def import_translations(db, data, replace, actor):
    meta = {m["code"]: m for m in ((data or {}).get("locales") or [])}
    made = 0
    for code, msgs in ((data or {}).get("messages") or {}).items():
        loc = db.execute(select(Locale).where(Locale.code == code)).scalar_one_or_none()
        if loc is None:
            m = meta.get(code, {})
            loc = Locale(code=code, name=m.get("name") or code, dir=m.get("dir") or "ltr",
                         enabled=m.get("enabled", True), is_default=m.get("isDefault", False))
            db.add(loc)
            db.flush()
        for k, v in (msgs or {}).items():
            row = db.execute(
                select(Translation).where(Translation.locale_id == loc.id,
                                          Translation.key == k)).scalar_one_or_none()
            if row is None:
                db.add(Translation(locale_id=loc.id, key=k, value=v, updated_by=actor))
                made += 1
            elif replace:
                row.value = v
                row.updated_by = actor
                made += 1
    db.flush()
    return {"applied": made}


# ============================================================== freezes
def export_freezes(db, **_):
    rows = db.execute(select(FreezeWindow).order_by(FreezeWindow.starts_at)).scalars().all()
    return [{"name": f.name,
             "startsAt": f.starts_at.isoformat() if f.starts_at else None,
             "endsAt": f.ends_at.isoformat() if f.ends_at else None,
             "environmentPattern": f.environment_pattern, "reason": f.reason,
             "enabled": f.enabled} for f in rows]


def import_freezes(db, data, replace, actor):
    if replace:
        for f in db.execute(select(FreezeWindow)).scalars().all():
            db.delete(f)
        db.flush()
    n = 0
    for e in data or []:
        db.add(FreezeWindow(
            name=e.get("name") or "Change freeze", starts_at=_parse_dt(e.get("startsAt")),
            ends_at=_parse_dt(e.get("endsAt")),
            environment_pattern=e.get("environmentPattern") or "*",
            reason=e.get("reason") or "", enabled=bool(e.get("enabled", True)),
            created_by=actor))
        n += 1
    db.flush()
    return {"created": n}


# ============================================================== dispatch
_EXPORTERS = {"roles": export_roles, "groups": export_groups, "users": export_users,
              "policies": export_policies, "settings": export_settings,
              "translations": export_translations, "freezes": export_freezes}
_IMPORTERS = {"roles": import_roles, "groups": import_groups, "users": import_users,
              "policies": import_policies, "settings": import_settings,
              "translations": import_translations, "freezes": import_freezes}


def export_section(db, name, include_secrets=False):
    return _EXPORTERS[name](db, include_secrets=include_secrets)


def import_section(db, name, data, replace, actor):
    return _IMPORTERS[name](db, data, replace, actor)


def export_bundle(db, includes, include_secrets=False):
    picked = [s for s in SECTIONS if s in includes]
    return {"version": 1, "exportedAt": utcnow().isoformat(),
            "includeSecrets": include_secrets,
            "sections": {name: export_section(db, name, include_secrets) for name in picked}}


def import_bundle(db, bundle, includes, replace, actor):
    sections = (bundle or {}).get("sections", {})
    results = {}
    for name in _IMPORT_ORDER:
        if name in includes and name in sections:
            results[name] = import_section(db, name, sections[name], replace, actor)
    db.commit()
    return results
