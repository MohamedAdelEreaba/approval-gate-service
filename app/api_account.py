"""Self-service account endpoints — the things a user does for their own login.

  * change your password (while signed in)
  * forgot-password: request a reset link, then set a new password with the token
  * notification preferences (which events reach you, and by email)

Password reset works only for LOCAL accounts (Keycloak identities manage their
password in Keycloak) and only when a mail server is configured. Responses never
reveal whether an account exists, so the endpoint can't be used to enumerate users.
"""
import hashlib
import logging
import secrets
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import or_, select

from . import audit, notify, pwpolicy, settings_store
from .config import settings
from .db import get_db
from .models import SRC_LOCAL, PasswordReset, User
from .security import (hash_password, require_user, revoke_sessions, start_session,
                       verify_password)
from .util import utcnow

log = logging.getLogger("approval.account")
router = APIRouter(prefix="/api", tags=["account"])

_RESET_TTL_MINUTES = 30

# Events a user can tune, with the settings key that carries the system default.
NOTIFY_EVENTS = [
    ("stage_open", "A build is waiting for my approval"),
    ("decided", "A build I'm involved in is decided"),
    ("escalated", "A stage I hold is escalated to me"),
    ("expiring", "A pending build is about to expire"),
    ("sla_breached", "A build breaches its SLA"),
]


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _min_length(db) -> int:
    return max(1, int(settings_store.get(db, "password.min_length") or 8))


# ---- change password (signed in) ------------------------------------------
class ChangePasswordIn(BaseModel):
    currentPassword: str
    newPassword: str


@router.post("/account/password", summary="Change my own password")
def change_password(body: ChangePasswordIn, request: Request, db=Depends(get_db),
                    user=Depends(require_user)):
    if user.auth_source != SRC_LOCAL or not user.password_hash:
        raise HTTPException(400, "This account signs in through Keycloak; "
                                 "change your password there.")
    if not verify_password(body.currentPassword, user.password_hash):
        raise HTTPException(400, "Your current password is incorrect.")
    problem = pwpolicy.validate(db, body.newPassword, user.username)
    if problem:
        raise HTTPException(400, problem)
    if body.newPassword == body.currentPassword:
        raise HTTPException(400, "The new password must be different from the current one.")
    user.password_hash = hash_password(body.newPassword)
    audit.record(db, "account.password_changed", target=f"user:{user.username}",
                 **audit.for_actor(user), summary="changed own password")
    # Changing the password logs out every OTHER session (bump the epoch), then
    # re-issues THIS one so the person stays signed in where they made the change.
    revoke_sessions(db, user)
    start_session(request, user)
    db.commit()
    return {"ok": True}


# ---- forgot / reset password ----------------------------------------------
class ForgotIn(BaseModel):
    identifier: str            # username or email


@router.post("/auth/forgot", summary="Request a password-reset link")
def forgot_password(body: ForgotIn, db=Depends(get_db)):
    """Emails a one-time reset link if the identifier matches a local account.
    Always returns ok — it never reveals whether an account exists."""
    ident = (body.identifier or "").strip()
    generic = {"ok": True,
               "message": "If that account exists, a reset link has been emailed."}
    smtp = settings_store.smtp(db)
    if not ident or not settings.local_enabled or not smtp.get("host"):
        return generic
    user = db.execute(
        select(User).where(
            or_(User.username == ident, User.email == ident),
            User.auth_source == SRC_LOCAL, User.is_active.is_(True))
    ).scalars().first()
    if user is None or not user.email:
        return generic
    token = secrets.token_urlsafe(32)
    db.add(PasswordReset(user_id=user.id, token_hash=_hash(token),
                         expires_at=utcnow() + timedelta(minutes=_RESET_TTL_MINUTES)))
    audit.record(db, "account.reset_requested", target=f"user:{user.username}",
                 actor="system", summary="password reset requested")
    db.commit()
    link = f"{settings.PUBLIC_BASE_URL}/reset?token={token}"
    text = (f"A password reset was requested for your Approval Gate account "
            f"({user.username}).\n\nReset it here (valid for {_RESET_TTL_MINUTES} "
            f"minutes):\n{link}\n\nIf you didn't request this, ignore this email.")
    html = notify.html_email(
        "Reset your password",
        (f"A password reset was requested for your Approval Gate account "
         f"(<b>{user.username}</b>).<br><br>Click the button below to choose a new "
         f"password. This link is valid for <b>{_RESET_TTL_MINUTES} minutes</b>.<br><br>"
         f"<span style=\"color:#94a3b8;\">If you didn't request this, you can safely "
         f"ignore this email — your password won't change.</span>"),
        "Reset password", link)
    try:
        notify._send_email("[Approval Gate] Reset your password", text, [user.email],
                           smtp, html=html)
    except Exception as exc:                       # never leak failure to the caller
        log.warning("reset email failed: %s", exc)
    return generic


class ResetIn(BaseModel):
    token: str
    newPassword: str


@router.post("/auth/reset", summary="Set a new password with a reset token")
def reset_password(body: ResetIn, db=Depends(get_db)):
    row = db.execute(
        select(PasswordReset).where(
            PasswordReset.token_hash == _hash(body.token or ""),
            PasswordReset.used.is_(False))
    ).scalars().first()
    if row is None or (row.expires_at and utcnow() >= row.expires_at):
        raise HTTPException(400, "This reset link is invalid or has expired.")
    user = db.get(User, row.user_id)
    if user is None or user.auth_source != SRC_LOCAL:
        raise HTTPException(400, "This reset link is invalid or has expired.")
    problem = pwpolicy.validate(db, body.newPassword, user.username)
    if problem:
        raise HTTPException(400, problem)
    user.password_hash = hash_password(body.newPassword)
    row.used = True
    revoke_sessions(db, user)                       # log out everywhere after a reset
    audit.record(db, "account.password_reset", target=f"user:{user.username}",
                 actor="system", summary="password reset via emailed link")
    db.commit()
    return {"ok": True}


# ---- notification preferences ---------------------------------------------
def _effective_prefs(db, user) -> dict:
    prefs = user.notify_prefs or {}
    events = prefs.get("events") or {}
    out_events = {}
    for key, _label in NOTIFY_EVENTS:
        system_default = bool(settings_store.get(db, f"notify.email.{key}"))
        out_events[key] = bool(events.get(key, system_default))
    return {"email": prefs.get("email", True), "events": out_events}


@router.get("/account/notifications", summary="My notification preferences")
def get_prefs(db=Depends(get_db), user=Depends(require_user)):
    return {"prefs": _effective_prefs(db, user),
            "events": [{"key": k, "label": lbl} for k, lbl in NOTIFY_EVENTS]}


class PrefsIn(BaseModel):
    email: bool = True
    events: dict = {}


@router.put("/account/notifications", summary="Update my notification preferences")
def set_prefs(body: PrefsIn, db=Depends(get_db), user=Depends(require_user)):
    valid = {k for k, _ in NOTIFY_EVENTS}
    events = {k: bool(v) for k, v in (body.events or {}).items() if k in valid}
    user.notify_prefs = {"email": bool(body.email), "events": events}
    db.commit()
    return {"ok": True, "prefs": _effective_prefs(db, user)}
