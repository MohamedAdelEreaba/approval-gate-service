"""JSON admin API — policies, identity, audit, delegations and metrics.

Every handler is guarded by a *permission*, never a role name (see
app/permissions.py). Roles are just the thing that carries permissions, and they
are editable at runtime, so an operator can reshape who-can-do-what without a
deployment.
"""
import csv
import io
import re

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy import func, select

from . import audit, pwpolicy, settings_store
from . import permissions as perms
from .config import settings
from .db import get_db
from .models import (SRC_LOCAL, ApprovalPolicy, ApprovalRun, Delegation, Group,
                     PolicyChangeRequest, PolicyStage, Role, User)
from .policy import (match_policy, move_stage, next_order_index, renumber,
                    stage_specs)
from .rbac import (add_member, assign_role, attach_role_to_group,
                   detach_role_from_group, get_group, get_role, list_groups,
                   list_roles, remove_member, revoke_role, role_key,
                   sync_all_from_keycloak, would_orphan_user_admin)
from .security import (hash_password, require, require_user, revoke_sessions,
                       voter_key)
from .util import utcnow

router = APIRouter(prefix="/api", tags=["admin-api"])

# Reading the audit trail or the dashboard is granted to several roles.
_OBSERVE = (perms.AUDIT_VIEW,)
_DASHBOARD = (perms.DASHBOARD_VIEW,)


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9._-]+", "-", (value or "").strip().lower()).strip("-")[:64]


def _page_slice(rows, page: int, page_size: int):
    """Paginate an already-filtered list, returning the standard envelope.

    These boards are small enough to sort and filter in Python — a role or group
    catalogue is tens of rows, not millions — and doing it here keeps the derived
    fields (holder counts, stage usage) available for filtering.
    """
    size = min(max(1, page_size), 200)
    total = len(rows)
    pages = max(1, -(-total // size))
    page = min(max(1, page), pages)
    start = (page - 1) * size
    return rows[start:start + size], {"page": page, "pages": pages,
                                      "pageSize": size, "total": total}


# ================================================================= policies
def _stage_dto(s):
    return {"id": s.id, "order": s.order_index, "name": s.name,
            "approverRole": s.approver_role, "minApprovals": s.min_approvals,
            "instructions": s.instructions}


def _callback_config_dto(cfg):
    """Policy callback config for the UI — secrets are reported as set/not, never
    returned."""
    cfg = cfg or {}
    return {
        "url": cfg.get("url", ""), "method": cfg.get("method", "POST"),
        "headers": cfg.get("headers", []), "payload": cfg.get("payload", ""),
        "authType": cfg.get("authType", "none"), "username": cfg.get("username", ""),
        "passwordSet": bool(cfg.get("password")), "tokenSet": bool(cfg.get("token")),
    }


def _apply_callback_config(existing, incoming):
    """Persist a callback config, encrypting secrets; a blank secret keeps the
    stored one so editing the policy doesn't wipe the password."""
    from .crypto import encrypt
    existing, inc = existing or {}, incoming or {}
    auth = inc.get("authType") if inc.get("authType") in ("none", "basic", "bearer") else "none"
    out = {
        "url": (inc.get("url") or "").strip(),
        "method": (inc.get("method") or "POST").upper(),
        "headers": [{"key": (h.get("key") or "").strip(), "value": h.get("value") or ""}
                    for h in (inc.get("headers") or []) if (h.get("key") or "").strip()],
        "payload": inc.get("payload") or "",
        "authType": auth, "username": (inc.get("username") or "").strip(),
    }
    pw, tok = inc.get("password"), inc.get("token")
    out["password"] = encrypt(pw) if pw else existing.get("password", "")
    out["token"] = encrypt(tok) if tok else existing.get("token", "")
    return out


def _policy_dto(p, usage=0):
    return {
        "id": p.id, "key": p.key, "name": p.name, "description": p.description,
        "pipelinePattern": p.pipeline_pattern, "environmentPattern": p.environment_pattern,
        "branchPattern": p.branch_pattern, "priority": p.priority, "enabled": p.enabled,
        "requesterCannotApprove": p.requester_cannot_approve, "ttlHours": p.ttl_hours,
        "windowEnabled": p.window_enabled, "windowDays": p.window_days,
        "windowStart": p.window_start, "windowEnd": p.window_end, "windowTz": p.window_tz,
        "escalateHours": p.escalate_hours or 0, "escalateRole": p.escalate_role or "",
        "slaHours": p.sla_hours or 0,
        "callbackMode": p.callback_mode or "build",
        "callbackConfig": _callback_config_dto(p.callback_config),
        "autoApproveEnabled": p.auto_approve_enabled or False,
        "autoApprove": p.auto_approve or {},
        "updatedBy": p.updated_by, "updatedAt": p.updated_at.isoformat() if p.updated_at else None,
        "usage": usage, "stages": [_stage_dto(s) for s in p.stages],
    }


@router.get("/policies")
def list_policies(q: str = "", page: int = 1, pageSize: int = 25,
                  db=Depends(get_db), _u=Depends(require(perms.POLICY_MANAGE))):
    policies = db.execute(
        select(ApprovalPolicy).order_by(ApprovalPolicy.priority.desc(), ApprovalPolicy.key)
    ).scalars().all()
    if q:
        needle = q.strip().lower()
        policies = [p for p in policies
                    if needle in (p.key or "").lower()
                    or needle in (p.name or "").lower()
                    or needle in (p.pipeline_pattern or "").lower()
                    or needle in (p.environment_pattern or "").lower()]
    rows, meta = _page_slice(policies, page, pageSize)
    usage = {p.id: db.execute(
        select(func.count(ApprovalRun.id)).where(ApprovalRun.policy_id == p.id)
    ).scalar_one() for p in rows}
    return {"items": [_policy_dto(p, usage.get(p.id, 0)) for p in rows],
            "environments": settings.ENVIRONMENTS, **meta}


@router.get("/policies/dry-run")
def policy_dry_run(pipeline: str = "", environment: str = "", branch: str = "",
                   db=Depends(get_db), _u=Depends(require(perms.POLICY_MANAGE))):
    matched = match_policy(db, pipeline, environment, branch)
    return {"matched": _policy_dto(matched) if matched else None,
            "stages": stage_specs(matched) if matched else [],
            "fallback": None if matched else settings.NO_POLICY_BEHAVIOR}


@router.get("/policies/{policy_id}")
def get_policy(policy_id: int, db=Depends(get_db), _u=Depends(require(perms.POLICY_MANAGE))):
    p = db.get(ApprovalPolicy, policy_id)
    if not p:
        raise HTTPException(404, "not found")
    return _policy_dto(p)


class PolicyIn(BaseModel):
    key: str | None = None
    name: str = ""
    description: str = ""
    pipelinePattern: str = "*"
    environmentPattern: str = "*"
    branchPattern: str = "*"
    priority: int = 0
    enabled: bool = True
    requesterCannotApprove: bool = True
    ttlHours: int | None = None
    windowEnabled: bool = False
    windowDays: str = ""
    windowStart: str = ""
    windowEnd: str = ""
    windowTz: str = "UTC"
    escalateHours: int = 0
    escalateRole: str = ""
    slaHours: int = 0
    callbackMode: str = "build"
    callbackConfig: dict = {}
    autoApproveEnabled: bool = False
    autoApprove: dict = {}


def _apply(p, body: PolicyIn, user):
    p.name = body.name.strip()
    p.description = body.description.strip()
    p.pipeline_pattern = (body.pipelinePattern or "*").strip() or "*"
    p.environment_pattern = (body.environmentPattern or "*").strip() or "*"
    p.branch_pattern = (body.branchPattern or "*").strip() or "*"
    p.priority = body.priority
    p.enabled = body.enabled
    p.requester_cannot_approve = body.requesterCannotApprove
    p.ttl_hours = body.ttlHours or None
    p.window_enabled = body.windowEnabled
    p.window_days = (body.windowDays or "").strip()
    p.window_start = (body.windowStart or "").strip()
    p.window_end = (body.windowEnd or "").strip()
    p.window_tz = (body.windowTz or "UTC").strip() or "UTC"
    p.escalate_hours = max(0, body.escalateHours or 0)
    p.escalate_role = (body.escalateRole or "").strip()
    p.sla_hours = max(0, body.slaHours or 0)
    p.callback_mode = (body.callbackMode
                       if body.callbackMode in ("build", "azure_devops", "webhook") else "build")
    p.callback_config = _apply_callback_config(p.callback_config, body.callbackConfig)
    p.auto_approve_enabled = bool(body.autoApproveEnabled)
    # Keep only the keys the engine understands, coerced to safe types.
    cond = body.autoApprove or {}
    p.auto_approve = {
        "maxServices": int(cond.get("maxServices") or 0),
        "requireNoWorkItems": bool(cond.get("requireNoWorkItems")),
        "branchPattern": str(cond.get("branchPattern") or "").strip(),
    }
    p.updated_at, p.updated_by = utcnow(), user.label()


# ---- four-eyes change control ---------------------------------------------
def _change_control_on(db) -> bool:
    return bool(settings_store.get(db, "policy.require_change_approval"))


def _pcr_dto(cr: PolicyChangeRequest) -> dict:
    return {
        "id": cr.id, "policyId": cr.policy_id, "policyKey": cr.policy_key,
        "action": cr.action, "summary": cr.summary, "status": cr.status,
        "author": cr.author, "reviewer": cr.reviewer, "reviewNote": cr.review_note,
        "before": cr.before or {}, "proposed": cr.proposed or {},
        "createdAt": cr.created_at.isoformat() if cr.created_at else None,
        "reviewedAt": cr.reviewed_at.isoformat() if cr.reviewed_at else None,
    }


def _submit_change(db, user, action: str, policy, body: "PolicyIn | None", key: str) -> dict:
    """Raise a pending change request instead of applying the edit directly."""
    cr = PolicyChangeRequest(
        policy_id=policy.id if policy else None, policy_key=key, action=action,
        proposed=(body.model_dump() if body else {}),
        before=(_policy_dto(policy) if policy else {}),
        summary=f"{action} policy '{key}'",
        author=user.label(), author_key=voter_key(user))
    db.add(cr)
    db.flush()
    audit.record(db, "policy.change_requested", target=f"policy:{key}",
                 **audit.for_actor(user), summary=f"requested to {action} policy '{key}'")
    db.commit()
    return {"pending": True, "changeRequest": _pcr_dto(cr)}


@router.post("/policies", status_code=201)
def create_policy(body: PolicyIn, db=Depends(get_db),
                  user=Depends(require(perms.POLICY_MANAGE))):
    key = _slug(body.key or body.name or "")
    if not key:
        raise HTTPException(400, "a policy needs a key")
    if db.execute(select(ApprovalPolicy).where(ApprovalPolicy.key == key)).scalar_one_or_none():
        raise HTTPException(409, f"a policy with key '{key}' already exists")
    body.key = key
    if _change_control_on(db):
        return _submit_change(db, user, "create", None, body, key)
    p = ApprovalPolicy(key=key)
    _apply(p, body, user)
    db.add(p)
    db.flush()
    audit.record(db, "policy.created", target=f"policy:{key}", **audit.for_actor(user),
                 summary=f"created policy '{key}'")
    db.commit()
    return _policy_dto(p)


@router.put("/policies/{policy_id}")
def update_policy(policy_id: int, body: PolicyIn, db=Depends(get_db),
                  user=Depends(require(perms.POLICY_MANAGE))):
    p = db.get(ApprovalPolicy, policy_id)
    if not p:
        raise HTTPException(404, "not found")
    if _change_control_on(db):
        body.key = p.key
        return _submit_change(db, user, "update", p, body, p.key)
    _apply(p, body, user)
    db.commit()
    return _policy_dto(p)


@router.delete("/policies/{policy_id}")
def delete_policy(policy_id: int, db=Depends(get_db),
                  user=Depends(require(perms.POLICY_MANAGE))):
    p = db.get(ApprovalPolicy, policy_id)
    if p:
        key = p.key
        if _change_control_on(db):
            return _submit_change(db, user, "delete", p, None, key)
        db.delete(p)
        audit.record(db, "policy.deleted", target=f"policy:{key}", **audit.for_actor(user),
                     summary=f"deleted policy '{key}'")
        db.commit()
    return {"ok": True}


# ---- change-request review + apply -----------------------------------------
@router.get("/policy-changes", summary="Pending & recent policy change requests")
def list_policy_changes(db=Depends(get_db), _u=Depends(require(perms.POLICY_MANAGE))):
    rows = db.execute(
        select(PolicyChangeRequest).order_by(PolicyChangeRequest.created_at.desc())
        .limit(100)).scalars().all()
    return {"items": [_pcr_dto(cr) for cr in rows],
            "pending": sum(1 for cr in rows if cr.status == "pending")}


class ReviewIn(BaseModel):
    note: str = ""


def _apply_change(db, cr: PolicyChangeRequest, user) -> None:
    """Carry out an approved change request against the live policy."""
    body = PolicyIn(**cr.proposed) if cr.proposed else None
    if cr.action == "delete":
        p = db.get(ApprovalPolicy, cr.policy_id) if cr.policy_id else None
        if p is not None:
            db.delete(p)
    elif cr.action == "create":
        key = _slug((body.key if body else "") or cr.policy_key)
        p = ApprovalPolicy(key=key)
        _apply(p, body, user)
        db.add(p)
    else:  # update
        p = db.get(ApprovalPolicy, cr.policy_id) if cr.policy_id else None
        if p is None:
            raise HTTPException(409, "the target policy no longer exists")
        _apply(p, body, user)


@router.post("/policy-changes/{cr_id}/approve", summary="Approve & apply a policy change")
def approve_policy_change(cr_id: int, body: ReviewIn, db=Depends(get_db),
                          user=Depends(require(perms.POLICY_MANAGE))):
    cr = db.get(PolicyChangeRequest, cr_id)
    if cr is None or cr.status != "pending":
        raise HTTPException(404, "no pending change request")
    # Four-eyes: the author can't approve their own change.
    if cr.author_key == voter_key(user):
        raise HTTPException(403, "a policy change must be approved by a different administrator")
    _apply_change(db, cr, user)
    cr.status = "applied"
    cr.reviewer = user.label()
    cr.review_note = body.note or ""
    cr.reviewed_at = utcnow()
    audit.record(db, "policy.change_approved", target=f"policy:{cr.policy_key}",
                 **audit.for_actor(user),
                 summary=f"approved & applied {cr.action} of policy '{cr.policy_key}'")
    db.commit()
    return _pcr_dto(cr)


@router.post("/policy-changes/{cr_id}/reject", summary="Reject a policy change")
def reject_policy_change(cr_id: int, body: ReviewIn, db=Depends(get_db),
                         user=Depends(require(perms.POLICY_MANAGE))):
    cr = db.get(PolicyChangeRequest, cr_id)
    if cr is None or cr.status != "pending":
        raise HTTPException(404, "no pending change request")
    cr.status = "rejected"
    cr.reviewer = user.label()
    cr.review_note = body.note or ""
    cr.reviewed_at = utcnow()
    audit.record(db, "policy.change_rejected", target=f"policy:{cr.policy_key}",
                 **audit.for_actor(user), summary=f"rejected {cr.action} of '{cr.policy_key}'")
    db.commit()
    return _pcr_dto(cr)


# ---- policy-as-code: export / import --------------------------------------
@router.get("/policies-export", summary="Export all policies as JSON (policy-as-code)")
def export_policies(db=Depends(get_db), _u=Depends(require(perms.POLICY_MANAGE))):
    rows = db.execute(select(ApprovalPolicy).order_by(ApprovalPolicy.key)).scalars().all()
    return {"version": 1, "policies": [_policy_dto(p) for p in rows]}


class ImportIn(BaseModel):
    policies: list[dict] = []
    replace: bool = False        # update existing keys too (else skip them)


@router.post("/policies-import", summary="Import policies from JSON (policy-as-code)")
def import_policies(body: ImportIn, db=Depends(get_db),
                    user=Depends(require(perms.POLICY_MANAGE))):
    created = updated = skipped = 0
    for raw in body.policies or []:
        key = _slug(raw.get("key") or raw.get("name") or "")
        if not key:
            skipped += 1
            continue
        existing = db.execute(
            select(ApprovalPolicy).where(ApprovalPolicy.key == key)).scalar_one_or_none()
        if existing and not body.replace:
            skipped += 1
            continue
        pin = PolicyIn(**{k: v for k, v in raw.items() if k in PolicyIn.model_fields})
        p = existing or ApprovalPolicy(key=key)
        _apply(p, pin, user)
        if not existing:
            db.add(p)
            db.flush()
            created += 1
        else:
            updated += 1
        # Rebuild stages from the import. Delete-then-flush before re-inserting so
        # the (policy_id, order_index) unique constraint isn't violated mid-flush.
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
    audit.record(db, "policy.imported", target="policy:bulk", **audit.for_actor(user),
                 summary=f"imported policies: {created} created, {updated} updated")
    db.commit()
    return {"ok": True, "created": created, "updated": updated, "skipped": skipped}


class StageIn(BaseModel):
    name: str = ""
    approverRole: str = ""
    minApprovals: int = 1
    instructions: str = ""


@router.post("/policies/{policy_id}/stages", status_code=201)
def add_stage(policy_id: int, body: StageIn, db=Depends(get_db),
              user=Depends(require(perms.POLICY_MANAGE))):
    p = db.get(ApprovalPolicy, policy_id)
    if not p:
        raise HTTPException(404, "not found")
    if not body.approverRole.strip():
        raise HTTPException(400, "a stage needs an approver role")
    nxt = next_order_index(p)
    p.stages.append(PolicyStage(order_index=nxt,
                                name=body.name.strip() or f"Stage {nxt}",
                                approver_role=role_key(body.approverRole),
                                min_approvals=max(1, body.minApprovals),
                                instructions=body.instructions.strip()))
    p.updated_at, p.updated_by = utcnow(), user.label()
    db.commit()
    return _policy_dto(p)


@router.put("/policies/{policy_id}/stages/{stage_id}")
def update_stage(policy_id: int, stage_id: int, body: StageIn, db=Depends(get_db),
                 user=Depends(require(perms.POLICY_MANAGE))):
    s = db.get(PolicyStage, stage_id)
    if not s or s.policy_id != policy_id:
        raise HTTPException(404, "not found")
    s.name = body.name.strip() or s.name
    s.approver_role = role_key(body.approverRole) or s.approver_role
    s.min_approvals = max(1, body.minApprovals)
    s.instructions = body.instructions.strip()
    s.policy.updated_at, s.policy.updated_by = utcnow(), user.label()
    db.commit()
    return _policy_dto(s.policy)


@router.delete("/policies/{policy_id}/stages/{stage_id}")
def delete_stage(policy_id: int, stage_id: int, db=Depends(get_db),
                 user=Depends(require(perms.POLICY_MANAGE))):
    s = db.get(PolicyStage, stage_id)
    if not s or s.policy_id != policy_id:
        raise HTTPException(404, "not found")
    p = s.policy
    p.stages.remove(s)
    db.flush()
    renumber(p)
    p.updated_at, p.updated_by = utcnow(), user.label()
    db.commit()
    return _policy_dto(p)


class MoveIn(BaseModel):
    direction: str = "up"


@router.post("/policies/{policy_id}/stages/{stage_id}/move")
def move_stage_api(policy_id: int, stage_id: int, body: MoveIn, db=Depends(get_db),
                   user=Depends(require(perms.POLICY_MANAGE))):
    s = db.get(PolicyStage, stage_id)
    if not s or s.policy_id != policy_id:
        raise HTTPException(404, "not found")
    move_stage(s.policy, s, -1 if body.direction == "up" else 1, db=db)
    s.policy.updated_at, s.policy.updated_by = utcnow(), user.label()
    db.commit()
    return _policy_dto(s.policy)


# ==================================================================== roles
def _role_dto(r, on_stages=False, holders=None):
    return {"id": r.id, "key": r.key, "name": r.name, "description": r.description,
            "source": r.source, "isSystem": r.is_system,
            "permissions": list(r.permissions or []),
            "directHolders": r.holder_count(),
            "holders": holders if holders is not None else r.holder_count(),
            "onStages": on_stages}


def _roles_on_stages(db):
    return {role_key(s.approver_role)
            for s in db.execute(select(PolicyStage)).scalars().all()}


@router.get("/permissions")
def permission_catalogue(_u=Depends(require_user)):
    """The vocabulary the role editor renders. Readable by any signed-in user so
    the UI can explain a permission it sees on someone's role."""
    return {"items": [{"key": k, "group": g, "description": d}
                      for k, g, d in perms.CATALOGUE]}


@router.get("/roles")
def list_roles_api(q: str = "", page: int = 1, pageSize: int = 25,
                   db=Depends(get_db),
                   _u=Depends(require(perms.ROLE_MANAGE, perms.POLICY_MANAGE,
                                      perms.USER_MANAGE))):
    """Readable by policy admins too — they must pick an approver role for a
    stage, which needs the catalogue but not the ability to edit it.

    Pickers that need the whole catalogue ask for a large `pageSize`.
    """
    on_stages = _roles_on_stages(db)
    users = db.execute(select(User).where(User.is_active.is_(True))).scalars().all()
    counts = {}
    for u in users:
        for r in u.roles():
            counts[r.id] = counts.get(r.id, 0) + 1

    roles = list_roles(db)
    if q:
        needle = q.strip().lower()
        roles = [r for r in roles
                 if needle in (r.key or "").lower()
                 or needle in (r.name or "").lower()
                 or any(needle in perm for perm in (r.permissions or []))]
    rows, meta = _page_slice(roles, page, pageSize)
    return {"items": [_role_dto(r, r.key in on_stages, counts.get(r.id, 0))
                      for r in rows], **meta}


@router.get("/roles/{role_id}")
def get_role_api(role_id: int, db=Depends(get_db), _u=Depends(require(perms.ROLE_MANAGE))):
    r = db.get(Role, role_id)
    if not r:
        raise HTTPException(404, "not found")
    direct = [{"id": a.user.id, "username": a.user.username, "source": a.source,
               "active": a.user.is_active, "via": "direct"}
              for a in r.assignments if a.user]
    viagroup = []
    for link in r.group_links:
        if not link.group:
            continue
        for m in link.group.memberships:
            if m.user:
                viagroup.append({"id": m.user.id, "username": m.user.username,
                                 "source": m.source, "active": m.user.is_active,
                                 "via": f"group:{link.group.key}"})
    dto = _role_dto(r, r.key in _roles_on_stages(db))
    dto["members"] = sorted(direct + viagroup, key=lambda m: m["username"])
    dto["groups"] = [{"id": l.group.id, "key": l.group.key}
                     for l in r.group_links if l.group]
    return dto


class RoleIn(BaseModel):
    key: str | None = None
    name: str = ""
    description: str = ""
    permissions: list[str] = []


@router.post("/roles", status_code=201)
def create_role_api(body: RoleIn, db=Depends(get_db),
                    user=Depends(require(perms.ROLE_MANAGE))):
    key = role_key(body.key or body.name or "")
    if not key:
        raise HTTPException(400, "a role needs a key")
    if get_role(db, key):
        raise HTTPException(409, f"a role with key '{key}' already exists")
    r = Role(key=key, name=body.name.strip() or key, description=body.description.strip(),
             source=SRC_LOCAL, permissions=perms.clean(body.permissions),
             updated_by=user.label())
    db.add(r)
    db.flush()
    audit.record(db, "role.created", target=f"role:{key}", **audit.for_actor(user),
                 summary=f"created role '{key}' with {len(r.permissions)} permission(s)")
    db.commit()
    return _role_dto(r)


@router.put("/roles/{role_id}")
def update_role_api(role_id: int, body: RoleIn, db=Depends(get_db),
                    user=Depends(require(perms.ROLE_MANAGE))):
    r = db.get(Role, role_id)
    if not r:
        raise HTTPException(404, "not found")
    before = set(r.permissions or [])
    r.name = body.name.strip() or r.key
    r.description = body.description.strip()
    r.permissions = perms.clean(body.permissions)
    r.updated_at, r.updated_by = utcnow(), user.label()
    db.flush()
    # Never let an edit lock every administrator out of user management.
    if would_orphan_user_admin(db):
        db.rollback()
        raise HTTPException(409, "that would leave nobody able to manage users")
    added = sorted(set(r.permissions) - before)
    removed = sorted(before - set(r.permissions))
    audit.record(db, "role.updated", target=f"role:{r.key}", **audit.for_actor(user),
                 summary=f"updated role '{r.key}'",
                 detail={"added": added, "removed": removed})
    db.commit()
    return _role_dto(r)


@router.delete("/roles/{role_id}")
def delete_role_api(role_id: int, db=Depends(get_db),
                    user=Depends(require(perms.ROLE_MANAGE))):
    r = db.get(Role, role_id)
    if not r:
        return {"ok": True}
    if r.is_system:
        raise HTTPException(409, f"'{r.key}' is a built-in role and cannot be deleted")
    if r.key in _roles_on_stages(db):
        raise HTTPException(
            409, f"'{r.key}' is named by a policy stage — repoint that stage first")
    key = r.key
    db.delete(r)
    db.flush()
    if would_orphan_user_admin(db):
        db.rollback()
        raise HTTPException(409, "that would leave nobody able to manage users")
    audit.record(db, "role.deleted", target=f"role:{key}", **audit.for_actor(user),
                 summary=f"deleted role '{key}'")
    db.commit()
    return {"ok": True}


# =================================================================== groups
def _group_dto(g):
    return {"id": g.id, "key": g.key, "name": g.name, "description": g.description,
            "source": g.source, "memberCount": g.member_count(),
            "roles": [{"id": r.id, "key": r.key} for r in g.roles()]}


@router.get("/groups")
def list_groups_api(q: str = "", page: int = 1, pageSize: int = 25,
                    db=Depends(get_db),
                    _u=Depends(require(perms.GROUP_MANAGE, perms.USER_MANAGE))):
    groups = list_groups(db)
    if q:
        needle = q.strip().lower()
        groups = [g for g in groups
                  if needle in (g.key or "").lower()
                  or needle in (g.name or "").lower()]
    rows, meta = _page_slice(groups, page, pageSize)
    return {"items": [_group_dto(g) for g in rows], **meta}


@router.get("/groups/{group_id}")
def get_group_api(group_id: int, db=Depends(get_db),
                  _u=Depends(require(perms.GROUP_MANAGE, perms.USER_MANAGE))):
    g = db.get(Group, group_id)
    if not g:
        raise HTTPException(404, "not found")
    dto = _group_dto(g)
    dto["members"] = sorted(
        [{"id": m.user.id, "username": m.user.username, "source": m.source,
          "active": m.user.is_active} for m in g.memberships if m.user],
        key=lambda m: m["username"])
    return dto


class GroupIn(BaseModel):
    key: str | None = None
    name: str = ""
    description: str = ""
    roleIds: list[int] = []


@router.post("/groups", status_code=201)
def create_group_api(body: GroupIn, db=Depends(get_db),
                     user=Depends(require(perms.GROUP_MANAGE))):
    key = role_key(body.key or body.name or "")
    if not key:
        raise HTTPException(400, "a group needs a key")
    if get_group(db, key):
        raise HTTPException(409, f"a group with key '{key}' already exists")
    g = Group(key=key, name=body.name.strip() or key,
              description=body.description.strip(), source=SRC_LOCAL,
              updated_by=user.label())
    db.add(g)
    db.flush()
    for rid in body.roleIds:
        role = db.get(Role, rid)
        if role:
            attach_role_to_group(db, g, role, added_by=user.label())
    audit.record(db, "group.created", target=f"group:{key}", **audit.for_actor(user),
                 summary=f"created group '{key}'")
    db.commit()
    return _group_dto(g)


@router.put("/groups/{group_id}")
def update_group_api(group_id: int, body: GroupIn, db=Depends(get_db),
                     user=Depends(require(perms.GROUP_MANAGE))):
    g = db.get(Group, group_id)
    if not g:
        raise HTTPException(404, "not found")
    g.name = body.name.strip() or g.key
    g.description = body.description.strip()
    g.updated_at, g.updated_by = utcnow(), user.label()
    wanted = {rid for rid in body.roleIds}
    for link in list(g.role_links):
        if link.role_id not in wanted:
            detach_role_from_group(db, g, link.role)
    for rid in wanted:
        role = db.get(Role, rid)
        if role:
            attach_role_to_group(db, g, role, added_by=user.label())
    db.flush()
    if would_orphan_user_admin(db):
        db.rollback()
        raise HTTPException(409, "that would leave nobody able to manage users")
    db.commit()
    return _group_dto(g)


@router.delete("/groups/{group_id}")
def delete_group_api(group_id: int, db=Depends(get_db),
                     user=Depends(require(perms.GROUP_MANAGE))):
    g = db.get(Group, group_id)
    if g:
        key = g.key
        db.delete(g)
        db.flush()
        if would_orphan_user_admin(db):
            db.rollback()
            raise HTTPException(409, "that would leave nobody able to manage users")
        audit.record(db, "group.deleted", target=f"group:{key}", **audit.for_actor(user),
                     summary=f"deleted group '{key}'")
        db.commit()
    return {"ok": True}


# ==================================================================== users
def _user_row(u):
    return {"id": u.id, "username": u.username, "displayName": u.display_name,
            "email": u.email, "authSource": u.auth_source, "role": u.role,
            "isActive": u.is_active, "roles": u.role_list(), "groups": u.group_list(),
            "lastLoginAt": u.last_login_at.isoformat() if u.last_login_at else None}


def _user_detail(u):
    dto = _user_row(u)
    dto["directRoles"] = [{"id": a.role.id, "key": a.role.key, "source": a.source,
                           "permissions": list(a.role.permissions or [])}
                          for a in u.role_assignments if a.role]
    dto["groupMemberships"] = [
        {"groupId": m.group.id, "key": m.group.key, "source": m.source,
         "roles": [r.key for r in m.group.roles()]}
        for m in u.group_memberships if m.group]
    dto["permissions"] = sorted(u.permissions())
    return dto


@router.get("/users")
def list_users_api(q: str = "", page: int = 1, pageSize: int = 50,
                   db=Depends(get_db), _u=Depends(require(perms.USER_MANAGE))):
    size = min(max(1, pageSize), 200)
    base, cq = select(User), select(func.count(User.id))
    if q:
        like = f"%{q.strip()}%"
        base, cq = base.where(User.username.ilike(like)), cq.where(User.username.ilike(like))
    total = db.execute(cq).scalar_one()
    pages = max(1, -(-total // size))
    page = min(max(1, page), pages)
    rows = db.execute(base.order_by(User.username).limit(size)
                      .offset((page - 1) * size)).scalars().all()
    return {"items": [_user_row(u) for u in rows], "page": page, "pages": pages,
            "total": total}


@router.get("/users/{user_id}")
def get_user_api(user_id: int, db=Depends(get_db), _u=Depends(require(perms.USER_MANAGE))):
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(404, "not found")
    return _user_detail(u)


class UserIn(BaseModel):
    username: str = ""
    displayName: str = ""
    email: str = ""
    password: str = ""
    roleIds: list[int] = []
    groupIds: list[int] = []


@router.post("/users", status_code=201)
def create_user_api(body: UserIn, db=Depends(get_db),
                    user=Depends(require(perms.USER_MANAGE))):
    if not body.username.strip() or not body.password:
        raise HTTPException(400, "a local user needs a username and a password")
    problem = pwpolicy.validate(db, body.password, body.username.strip())
    if problem:
        raise HTTPException(400, problem)
    if db.execute(select(User).where(User.username == body.username.strip())).scalar_one_or_none():
        raise HTTPException(409, f"a user named '{body.username}' already exists")
    u = User(username=body.username.strip(), password_hash=hash_password(body.password),
             display_name=(body.displayName or body.username).strip(),
             email=body.email.strip(), auth_source=SRC_LOCAL, is_active=True)
    db.add(u)
    db.flush()
    for rid in body.roleIds:
        role = db.get(Role, rid)
        if role:
            assign_role(db, u, role, source=SRC_LOCAL, added_by=user.label())
    for gid in body.groupIds:
        g = db.get(Group, gid)
        if g:
            add_member(db, u, g, source=SRC_LOCAL, added_by=user.label())
    audit.record(db, "user.created", target=f"user:{u.username}", **audit.for_actor(user),
                 summary=f"created local user '{u.username}'")
    db.commit()
    return _user_detail(u)


class UserProfileIn(BaseModel):
    displayName: str = ""
    email: str = ""
    isActive: bool = True


@router.put("/users/{user_id}")
def update_user_api(user_id: int, body: UserProfileIn, db=Depends(get_db),
                    user=Depends(require(perms.USER_MANAGE))):
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(404, "not found")
    u.display_name = body.displayName.strip() or u.username
    u.email = body.email.strip()
    deactivating = u.is_active and not body.isActive
    if deactivating and u.id == user.id:
        raise HTTPException(409, "you cannot deactivate your own account")
    u.is_active = body.isActive
    db.flush()
    if would_orphan_user_admin(db):
        db.rollback()
        raise HTTPException(409, "that would leave nobody able to manage users")
    db.commit()
    if deactivating:
        revoke_sessions(db, u)
        audit.record(db, "user.deactivated", target=f"user:{u.username}",
                     **audit.for_actor(user), summary=f"deactivated {u.username}",
                     commit=True)
    return _user_detail(u)


class PasswordIn(BaseModel):
    password: str


@router.post("/users/{user_id}/password")
def set_password_api(user_id: int, body: PasswordIn, db=Depends(get_db),
                     _u=Depends(require(perms.USER_MANAGE))):
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(404, "not found")
    if u.auth_source != SRC_LOCAL:
        raise HTTPException(400, "this is a Keycloak account — set its password in Keycloak")
    if not body.password:
        raise HTTPException(400, "password cannot be empty")
    problem = pwpolicy.validate(db, body.password, u.username)
    if problem:
        raise HTTPException(400, problem)
    u.password_hash = hash_password(body.password)
    db.commit()
    return {"ok": True}


class RoleRefIn(BaseModel):
    roleId: int


@router.post("/users/{user_id}/roles")
def add_user_role_api(user_id: int, body: RoleRefIn, db=Depends(get_db),
                      user=Depends(require(perms.USER_MANAGE))):
    u, r = db.get(User, user_id), db.get(Role, body.roleId)
    if not u or not r:
        raise HTTPException(404, "not found")
    if assign_role(db, u, r, source=SRC_LOCAL, added_by=user.label()):
        audit.record(db, "role.assigned", target=f"user:{u.username}",
                     **audit.for_actor(user), summary=f"gave {u.username} the {r.key} role")
        db.commit()
    return _user_detail(u)


@router.delete("/users/{user_id}/roles/{role_id}")
def remove_user_role_api(user_id: int, role_id: int, db=Depends(get_db),
                         user=Depends(require(perms.USER_MANAGE))):
    u, r = db.get(User, user_id), db.get(Role, role_id)
    if not u or not r:
        raise HTTPException(404, "not found")
    revoke_role(db, u, r)
    db.flush()
    if would_orphan_user_admin(db):
        db.rollback()
        raise HTTPException(409, "that would leave nobody able to manage users")
    audit.record(db, "role.revoked", target=f"user:{u.username}", **audit.for_actor(user),
                 summary=f"removed the {r.key} role from {u.username}")
    db.commit()
    return _user_detail(u)


class GroupRefIn(BaseModel):
    groupId: int


@router.post("/users/{user_id}/groups")
def add_user_group_api(user_id: int, body: GroupRefIn, db=Depends(get_db),
                       user=Depends(require(perms.USER_MANAGE))):
    u, g = db.get(User, user_id), db.get(Group, body.groupId)
    if not u or not g:
        raise HTTPException(404, "not found")
    if add_member(db, u, g, source=SRC_LOCAL, added_by=user.label()):
        audit.record(db, "membership.added", target=f"user:{u.username}",
                     **audit.for_actor(user), summary=f"added {u.username} to {g.key}")
        db.commit()
    return _user_detail(u)


@router.delete("/users/{user_id}/groups/{group_id}")
def remove_user_group_api(user_id: int, group_id: int, db=Depends(get_db),
                          user=Depends(require(perms.USER_MANAGE))):
    u, g = db.get(User, user_id), db.get(Group, group_id)
    if not u or not g:
        raise HTTPException(404, "not found")
    remove_member(db, u, g)
    db.flush()
    if would_orphan_user_admin(db):
        db.rollback()
        raise HTTPException(409, "that would leave nobody able to manage users")
    db.commit()
    return _user_detail(u)


@router.delete("/users/{user_id}")
def delete_user_api(user_id: int, db=Depends(get_db),
                    user=Depends(require(perms.USER_MANAGE))):
    u = db.get(User, user_id)
    if u:
        if u.id == user.id:
            raise HTTPException(409, "you cannot delete your own account")
        name = u.username
        db.delete(u)
        db.flush()
        if would_orphan_user_admin(db):
            db.rollback()
            raise HTTPException(409, "that would leave nobody able to manage users")
        audit.record(db, "user.deleted", target=f"user:{name}", **audit.for_actor(user),
                     summary=f"deleted user '{name}'")
        db.commit()
    return {"ok": True}


@router.post("/users/{user_id}/logout-everywhere")
def logout_everywhere_api(user_id: int, db=Depends(get_db),
                          user=Depends(require(perms.USER_MANAGE))):
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(404, "not found")
    revoke_sessions(db, u)
    audit.record(db, "user.sessions_revoked", target=f"user:{u.username}",
                 **audit.for_actor(user), summary=f"revoked all sessions for {u.username}",
                 commit=True)
    return {"ok": True}


@router.post("/keycloak/sync")
def keycloak_sync_api(db=Depends(get_db), user=Depends(require(perms.USER_MANAGE))):
    ok, msg = sync_all_from_keycloak(db)
    audit.record(db, "keycloak.bulk_sync", **audit.for_actor(user), summary=msg, commit=True)
    if not ok:
        raise HTTPException(400, msg)
    return {"ok": True, "message": msg}


# ==================================================================== audit
@router.get("/audit")
def list_audit_api(action: str = "", target: str = "", page: int = 1, pageSize: int = 50,
                   db=Depends(get_db), _u=Depends(require(*_OBSERVE))):
    size = min(max(1, pageSize), 200)
    total = audit.count_events(db, action=action, target=target)
    pages = max(1, -(-total // size))
    page = min(max(1, page), pages)
    events = audit.list_events(db, action=action, target=target,
                               limit=size, offset=(page - 1) * size)
    return {"items": [{"id": e.id, "at": e.at.isoformat() if e.at else None,
                       "action": e.action, "actor": e.actor, "target": e.target,
                       "summary": e.summary} for e in events],
            "page": page, "pages": pages, "total": total}


@router.get("/audit/verify", summary="Prove the audit chain has not been tampered with")
def verify_audit_api(db=Depends(get_db), _u=Depends(require(*_OBSERVE))):
    """Recompute the whole hash chain and report the first break, if any. A break
    means a row was edited, deleted or inserted after it was written."""
    return audit.verify(db)


@router.get("/audit.csv")
def export_audit_api(action: str = "", target: str = "", db=Depends(get_db),
                     _u=Depends(require(*_OBSERVE))):
    events = audit.list_events(db, action=action, target=target, limit=10000)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["at", "action", "actor", "target", "summary"])
    for e in events:
        writer.writerow([e.at.isoformat() if e.at else "", e.action, e.actor,
                         e.target, e.summary])
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=audit.csv"})


# ============================================================== delegations
def _deleg_dto(d, now):
    return {"id": d.id,
            "delegator": d.delegator.username if d.delegator else None,
            "delegate": d.delegate.username if d.delegate else None,
            "startsAt": d.starts_at.isoformat() if d.starts_at else None,
            "endsAt": d.ends_at.isoformat() if d.ends_at else None,
            "note": d.note, "active": d.active(now)}


@router.get("/delegations")
def list_delegations_api(db=Depends(get_db), user=Depends(require_user)):
    from .delegation import active_delegations_to
    now = utcnow()
    mine = db.execute(select(Delegation).where(Delegation.delegator_id == user.id)
                      .order_by(Delegation.created_at.desc())).scalars().all()
    to_me = active_delegations_to(db, user)
    candidates = db.execute(
        select(User).where(User.is_active.is_(True), User.id != user.id)
        .order_by(User.username)).scalars().all()
    return {"mine": [_deleg_dto(d, now) for d in mine],
            "toMe": [_deleg_dto(d, now) for d in to_me],
            "canDelegate": user.has(perms.DELEGATION_USE),
            "candidates": [{"id": u.id, "username": u.username,
                            "displayName": u.display_name} for u in candidates]}


class DelegationIn(BaseModel):
    delegateId: int
    endsAt: str | None = None
    note: str = ""


@router.post("/delegations", status_code=201)
def create_delegation_api(body: DelegationIn, db=Depends(get_db),
                          user=Depends(require(perms.DELEGATION_USE))):
    delegate = db.get(User, body.delegateId)
    if not delegate or delegate.id == user.id:
        raise HTTPException(400, "choose a different, valid user")
    ends = None
    if body.endsAt:
        from datetime import datetime
        for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d", "%Y-%m-%dT%H:%M:%S"):
            try:
                ends = datetime.strptime(body.endsAt, fmt)
                break
            except ValueError:
                continue
    d = Delegation(delegator_id=user.id, delegate_id=delegate.id, starts_at=utcnow(),
                   ends_at=ends, note=body.note.strip())
    db.add(d)
    audit.record(db, "delegation.created", target=f"user:{delegate.username}",
                 **audit.for_actor(user), summary=f"delegated approvals to {delegate.username}")
    db.commit()
    return _deleg_dto(d, utcnow())


@router.delete("/delegations/{delegation_id}")
def revoke_delegation_api(delegation_id: int, db=Depends(get_db), user=Depends(require_user)):
    d = db.get(Delegation, delegation_id)
    if d and d.delegator_id == user.id:
        who = d.delegate.username if d.delegate else "?"
        db.delete(d)
        audit.record(db, "delegation.revoked", target=f"user:{who}", **audit.for_actor(user),
                     summary=f"revoked delegation to {who}")
        db.commit()
    return {"ok": True}


# ================================================================== metrics
@router.get("/metrics/summary")
def metrics_summary_api(db=Depends(get_db), _u=Depends(require(*_DASHBOARD))):
    from .models import APPROVED, CB_FAILED, RunStage
    by_status = dict(db.execute(
        select(ApprovalRun.status, func.count(ApprovalRun.id))
        .group_by(ApprovalRun.status)).all())
    active_stages = db.execute(
        select(func.count(RunStage.id)).where(RunStage.status == "active")).scalar_one()
    failed = db.execute(
        select(func.count(ApprovalRun.id))
        .where(ApprovalRun.callback_state == CB_FAILED)).scalar_one()
    now = utcnow()
    active_deleg = sum(1 for d in db.execute(select(Delegation)).scalars().all()
                       if d.active(now))
    approved = db.execute(
        select(ApprovalRun.requested_at, ApprovalRun.completed_at)
        .where(ApprovalRun.status == APPROVED,
               ApprovalRun.completed_at.is_not(None))).all()
    durs = [(c - r).total_seconds() for r, c in approved if r and c]
    return {
        "byStatus": {s: by_status.get(s, 0) for s in
                     ("pending", "approved", "rejected", "expired", "canceled")},
        "activeStages": active_stages, "failedCallbacks": failed,
        "activeDelegations": active_deleg,
        "avgCompletionSeconds": round(sum(durs) / len(durs), 1) if durs else 0,
        "completedCount": len(durs),
    }


def _percentile(sorted_vals, p):
    if not sorted_vals:
        return 0
    k = (len(sorted_vals) - 1) * (p / 100)
    lo, hi = int(k), min(int(k) + 1, len(sorted_vals) - 1)
    return round(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo), 1)


@router.get("/analytics", summary="Lead-time and throughput analytics")
def analytics_api(days: int = 30, db=Depends(get_db), _u=Depends(require(*_DASHBOARD))):
    """Deeper than the dashboard summary: completion-time percentiles, a daily
    throughput trend, and per-policy / per-approver breakdowns over `days`."""
    from datetime import timedelta

    from .models import APPROVED, Decision
    since = utcnow() - timedelta(days=max(1, min(days, 365)))

    finished = db.execute(
        select(ApprovalRun.policy_name, ApprovalRun.status,
               ApprovalRun.requested_at, ApprovalRun.completed_at)
        .where(ApprovalRun.completed_at.is_not(None),
               ApprovalRun.completed_at >= since)).all()

    durs = sorted((c - r).total_seconds() for _n, _s, r, c in finished if r and c)
    # daily throughput
    trend = {}
    per_policy = {}
    for name, status, _r, c in finished:
        day = c.date().isoformat()
        trend[day] = trend.get(day, 0) + 1
        pp = per_policy.setdefault(name or "(none)", {"total": 0, "approved": 0, "rejected": 0})
        pp["total"] += 1
        if status in pp:
            pp[status] += 1

    # per-approver: approvals cast in the window
    decisions = db.execute(
        select(Decision.display_name, Decision.decision)
        .where(Decision.created_at >= since)).all()
    per_approver = {}
    for who, dec in decisions:
        pa = per_approver.setdefault(who or "?", {"approved": 0, "rejected": 0})
        if dec in pa:
            pa[dec] += 1

    return {
        "days": days,
        "completed": len(durs),
        "completionSeconds": {
            "p50": _percentile(durs, 50), "p90": _percentile(durs, 90),
            "p99": _percentile(durs, 99),
            "avg": round(sum(durs) / len(durs), 1) if durs else 0,
            "max": round(durs[-1], 1) if durs else 0,
        },
        "trend": [{"day": d, "count": trend[d]} for d in sorted(trend)],
        "byPolicy": [{"policy": k, **v} for k, v in
                     sorted(per_policy.items(), key=lambda kv: -kv[1]["total"])],
        "byApprover": [{"approver": k, **v} for k, v in
                       sorted(per_approver.items(),
                              key=lambda kv: -(kv[1]["approved"] + kv[1]["rejected"]))][:20],
    }


# =============================================================== api tokens
@router.get("/tokens", summary="My programmatic tokens")
def list_tokens_api(db=Depends(get_db), user=Depends(require_user)):
    """A token acts as YOU, so you manage your own — no extra permission needed.
    Only metadata is returned; the secret is shown once, at creation."""
    from .models import ApiToken
    rows = db.execute(
        select(ApiToken).where(ApiToken.user_id == user.id)
        .order_by(ApiToken.created_at.desc())).scalars().all()
    now = utcnow()
    return {"items": [{
        "id": t.id, "name": t.name, "prefix": t.prefix,
        "createdAt": t.created_at.isoformat() if t.created_at else None,
        "lastUsedAt": t.last_used_at.isoformat() if t.last_used_at else None,
        "expiresAt": t.expires_at.isoformat() if t.expires_at else None,
        "revoked": t.revoked, "active": t.usable(now),
    } for t in rows]}


class TokenIn(BaseModel):
    name: str = ""
    expiresInDays: int | None = None


@router.post("/tokens", status_code=201, summary="Mint a token (shown once)")
def create_token_api(body: TokenIn, db=Depends(get_db), user=Depends(require_user)):
    from datetime import timedelta

    from .models import ApiToken
    from .security import new_token
    full, prefix, digest = new_token()
    expires = (utcnow() + timedelta(days=body.expiresInDays)
               if body.expiresInDays else None)
    tok = ApiToken(user_id=user.id, name=(body.name or "token").strip()[:191],
                   prefix=prefix, token_hash=digest, created_by=user.label(),
                   expires_at=expires)
    db.add(tok)
    db.flush()
    audit.record(db, "token.created", target=f"user:{user.username}",
                 **audit.for_actor(user),
                 summary=f"minted API token '{tok.name}' ({prefix}…)")
    db.commit()
    # The ONLY time the plaintext is ever returned.
    return {"id": tok.id, "name": tok.name, "token": full, "prefix": prefix,
            "expiresAt": expires.isoformat() if expires else None}


@router.delete("/tokens/{token_id}", summary="Revoke a token")
def revoke_token_api(token_id: int, db=Depends(get_db), user=Depends(require_user)):
    from .models import ApiToken
    tok = db.get(ApiToken, token_id)
    if tok and tok.user_id == user.id and not tok.revoked:
        tok.revoked = True
        audit.record(db, "token.revoked", target=f"user:{user.username}",
                     **audit.for_actor(user), summary=f"revoked token '{tok.name}'")
        db.commit()
    return {"ok": True}
