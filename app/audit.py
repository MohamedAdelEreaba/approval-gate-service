"""The audit trail — an append-only record of who did what.

`record(...)` writes one AuditEvent. It never raises into the caller: an audit
write failing must not abort the action being audited (the decision is more
important than its log line), so failures are swallowed with a warning.
"""
import hashlib
import json
import logging

from sqlalchemy import select

from .models import AuditEvent
from .util import utcnow

log = logging.getLogger("approval.audit")


def _digest(prev_hash: str, ev: AuditEvent) -> str:
    """Hash of one event's content, chained to the previous event's hash.

    Deterministic: the same event with the same predecessor always hashes the
    same, so the chain can be recomputed and compared at any time.
    """
    payload = json.dumps({
        "at": ev.at.isoformat() if ev.at else "",
        "action": ev.action or "", "actor": ev.actor or "",
        "actor_key": ev.actor_key or "", "target": ev.target or "",
        "summary": ev.summary or "", "detail": ev.detail or {},
        "prev": prev_hash or "",
    }, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


def _latest_hash(db) -> str:
    row = db.execute(
        select(AuditEvent.entry_hash).order_by(AuditEvent.id.desc()).limit(1)
    ).scalar_one_or_none()
    return row or ""


def record(db, action: str, *, actor="system", actor_key="", target="",
           summary="", detail=None, commit=False):
    """Append one audit event. Set commit=True to flush+commit here; otherwise it
    rides along with the caller's transaction.

    Each event is hash-chained to the one before it (see _digest), so the trail
    is tamper-evident: any later edit or deletion breaks every subsequent hash,
    which `verify()` detects.
    """
    try:
        prev = _latest_hash(db)
        ev = AuditEvent(at=utcnow(), action=action, actor=actor or "system",
                        actor_key=actor_key or "", target=target or "",
                        summary=summary or "", detail=detail or {}, prev_hash=prev)
        ev.entry_hash = _digest(prev, ev)
        db.add(ev)
        if commit:
            db.commit()
        else:
            db.flush()
        return ev
    except Exception as exc:                      # never let auditing break the action
        log.warning("audit write failed for %s: %s", action, exc)
        try:
            db.rollback()
        except Exception:
            pass
        return None


def verify(db) -> dict:
    """Recompute the whole chain and report the first break, if any.

    A break means a row was edited, deleted or inserted after the fact — the
    stored hash no longer matches the content, or the prev-pointer no longer
    matches its predecessor.
    """
    events = db.execute(select(AuditEvent).order_by(AuditEvent.id.asc())).scalars().all()
    prev = ""
    for ev in events:
        if (ev.prev_hash or "") != prev:
            return {"ok": False, "checked": len(events), "brokenAt": ev.id,
                    "reason": "prev-hash does not match the preceding event"}
        expected = _digest(prev, ev)
        if (ev.entry_hash or "") != expected:
            return {"ok": False, "checked": len(events), "brokenAt": ev.id,
                    "reason": "event content does not match its stored hash"}
        prev = ev.entry_hash
    return {"ok": True, "checked": len(events), "brokenAt": None,
            "reason": "the audit chain is intact"}


def for_actor(user):
    """Convenience: the (actor, actor_key) pair for a signed-in user."""
    if user is None:
        return {"actor": "system", "actor_key": ""}
    from .security import voter_key
    return {"actor": user.label(), "actor_key": voter_key(user)}


def list_events(db, action="", target="", actor="", limit=100, offset=0):
    q = select(AuditEvent)
    if action:
        q = q.where(AuditEvent.action == action)
    if target:
        q = q.where(AuditEvent.target == target)
    if actor:
        q = q.where(AuditEvent.actor == actor)
    q = q.order_by(AuditEvent.at.desc(), AuditEvent.id.desc())
    return db.execute(q.limit(limit).offset(offset)).scalars().all()


def count_events(db, action="", target="", actor="") -> int:
    from sqlalchemy import func
    q = select(func.count(AuditEvent.id))
    if action:
        q = q.where(AuditEvent.action == action)
    if target:
        q = q.where(AuditEvent.target == target)
    if actor:
        q = q.where(AuditEvent.actor == actor)
    return db.execute(q).scalar_one()
