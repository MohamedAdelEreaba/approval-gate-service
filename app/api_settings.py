"""Admin configuration API — runtime settings and change-freeze calendars.

Settings (settings.manage): the governed, audited alternative to redeploying with
new environment variables — see app/settings_store.py for the registry.

Freeze windows (freeze.manage): release blackout date ranges; while one is active
and matches a build's environment, approvals for that build are paused.
"""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select

from . import audit, settings_store
from . import permissions as perms
from .config import settings as app_settings
from .db import get_db
from .models import FreezeWindow
from .security import require
from .util import utcnow

router = APIRouter(prefix="/api", tags=["admin-config"])


# ---- runtime settings ------------------------------------------------------
@router.get("/settings", summary="All runtime settings with their current values")
def list_settings(db=Depends(get_db), _u=Depends(require(perms.SETTINGS_MANAGE))):
    return {"items": settings_store.catalogue(db)}


class SettingIn(BaseModel):
    key: str
    value: object


@router.put("/settings", summary="Change one runtime setting")
def set_setting(body: SettingIn, db=Depends(get_db),
                user=Depends(require(perms.SETTINGS_MANAGE))):
    try:
        settings_store.set(db, body.key, body.value, actor=user.label())
    except KeyError:
        raise HTTPException(404, f"unknown setting {body.key!r}")
    # Never let a secret's value reach the audit trail or the response body.
    secret = settings_store.is_secret(body.key)
    audit.record(db, "settings.updated", target=f"setting:{body.key}",
                 **audit.for_actor(user),
                 summary=(f"updated {body.key} (secret)" if secret
                          else f"set {body.key} = {settings_store.get(db, body.key)}"))
    db.commit()
    if secret:
        return {"ok": True, "key": body.key, "value": "",
                "secretSet": settings_store.is_set(db, body.key)}
    return {"ok": True, "key": body.key, "value": settings_store.get(db, body.key)}


@router.get("/settings/integrations", summary="OIDC integration configuration (read-only)")
def integrations_info(_u=Depends(require(perms.SETTINGS_MANAGE))):
    """OIDC / Keycloak stays environment-driven — changing the auth mode or issuer
    at runtime can't be done safely (the client is wired at startup and a bad value
    would lock everyone out). Active Directory and SMTP are editable above, in the
    settings groups. Secrets are shown only as configured/not — never their values."""
    s = app_settings
    return {
        "oidc": {"mode": s.AUTH_MODE, "issuer": s.OIDC_ISSUER,
                 "clientId": s.OIDC_CLIENT_ID, "clientSecretSet": bool(s.OIDC_CLIENT_SECRET),
                 "configured": bool(s.OIDC_ISSUER),
                 "note": "Managed in the environment. For corporate AD, federate it into "
                         "Keycloak (User Federation → LDAP) — see docs/active-directory.md."},
    }


# ---- change-freeze calendars -----------------------------------------------
def _freeze_dto(f: FreezeWindow) -> dict:
    return {
        "id": f.id, "name": f.name,
        "startsAt": f.starts_at.isoformat() if f.starts_at else None,
        "endsAt": f.ends_at.isoformat() if f.ends_at else None,
        "environmentPattern": f.environment_pattern, "reason": f.reason,
        "enabled": f.enabled, "active": f.active(), "createdBy": f.created_by,
    }


def _parse_dt(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        raise HTTPException(400, f"invalid datetime: {value!r}")


@router.get("/freeze-windows", summary="Change-freeze calendar entries")
def list_freezes(db=Depends(get_db), _u=Depends(require(perms.FREEZE_MANAGE))):
    rows = db.execute(select(FreezeWindow).order_by(FreezeWindow.starts_at.desc())).scalars().all()
    return {"items": [_freeze_dto(f) for f in rows]}


class FreezeIn(BaseModel):
    name: str = ""
    startsAt: str | None = None
    endsAt: str | None = None
    environmentPattern: str = "*"
    reason: str = ""
    enabled: bool = True


@router.post("/freeze-windows", status_code=201, summary="Declare a change freeze")
def create_freeze(body: FreezeIn, db=Depends(get_db),
                  user=Depends(require(perms.FREEZE_MANAGE))):
    starts, ends = _parse_dt(body.startsAt), _parse_dt(body.endsAt)
    if starts and ends and ends <= starts:
        raise HTTPException(400, "the freeze must end after it starts")
    f = FreezeWindow(name=(body.name or "Change freeze").strip()[:191],
                     starts_at=starts or utcnow(), ends_at=ends,
                     environment_pattern=(body.environmentPattern or "*").strip(),
                     reason=body.reason or "", enabled=body.enabled,
                     created_by=user.label())
    db.add(f)
    db.flush()
    audit.record(db, "freeze.created", target=f"freeze:{f.id}", **audit.for_actor(user),
                 summary=f"change freeze '{f.name}' ({f.environment_pattern})")
    db.commit()
    return _freeze_dto(f)


@router.put("/freeze-windows/{freeze_id}", summary="Edit a change freeze")
def update_freeze(freeze_id: int, body: FreezeIn, db=Depends(get_db),
                  user=Depends(require(perms.FREEZE_MANAGE))):
    f = db.get(FreezeWindow, freeze_id)
    if f is None:
        raise HTTPException(404, "no such freeze window")
    f.name = (body.name or f.name).strip()[:191]
    if body.startsAt is not None:
        f.starts_at = _parse_dt(body.startsAt)
    if body.endsAt is not None:
        f.ends_at = _parse_dt(body.endsAt)
    f.environment_pattern = (body.environmentPattern or "*").strip()
    f.reason = body.reason or ""
    f.enabled = body.enabled
    audit.record(db, "freeze.updated", target=f"freeze:{f.id}", **audit.for_actor(user),
                 summary=f"updated change freeze '{f.name}'")
    db.commit()
    return _freeze_dto(f)


@router.delete("/freeze-windows/{freeze_id}", summary="Remove a change freeze")
def delete_freeze(freeze_id: int, db=Depends(get_db),
                  user=Depends(require(perms.FREEZE_MANAGE))):
    f = db.get(FreezeWindow, freeze_id)
    if f is not None:
        audit.record(db, "freeze.deleted", target=f"freeze:{f.id}", **audit.for_actor(user),
                     summary=f"removed change freeze '{f.name}'")
        db.delete(f)
        db.commit()
    return {"ok": True}
