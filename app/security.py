"""Authentication and the current-user seam.

Three postures (`AUTH_MODE`): `local`, `keycloak`, or `hybrid` (both at once).
Whichever signed a session in, the rest of the app reads the same `User` — its
groups and role come from the service's own membership tables, never from the mode.
`security.current_user` is that single seam.
"""
import hashlib
import hmac
import os
import secrets
import time

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select

from .config import settings
from .db import get_db
from .models import SRC_KEYCLOAK, SRC_LOCAL, User
from .rbac import sync_keycloak_groups
from .util import utcnow

_ITER = 200_000


# ---- passwords (local accounts) --------------------------------------------
def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _ITER)
    return f"{salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, dk_hex = (stored or "").split("$", 1)
    except ValueError:
        return False
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), _ITER)
    return hmac.compare_digest(dk.hex(), dk_hex)


# A valid-shaped hash to verify against when the username is unknown, so a missing
# account and a wrong password take the same time — no username enumeration oracle.
_DUMMY_HASH = hash_password("timing-equalizer")


def authenticate_local(db, username: str, password: str):
    """Verify a local username/password. Only local, active accounts qualify."""
    user = db.execute(select(User).where(User.username == username)).scalar_one_or_none()
    usable = user and user.password_hash and user.is_active \
        and user.auth_source == SRC_LOCAL
    stored = user.password_hash if (user and user.password_hash) else _DUMMY_HASH
    ok = verify_password(password, stored)
    if not usable or not ok:
        return None
    user.last_login_at = utcnow()
    db.commit()
    return user


# ---- Keycloak identity -----------------------------------------------------
def upsert_from_claims(db, claims: dict) -> User:
    """Create or refresh the local mirror of a Keycloak identity, then sync its
    groups per KEYCLOAK_GROUP_SYNC."""
    subject = claims.get("sub") or ""
    username = (claims.get("preferred_username") or claims.get("email")
                or subject or "unknown")

    raw_groups = claims.get(settings.OIDC_GROUPS_CLAIM) or []
    if isinstance(raw_groups, str):
        raw_groups = [raw_groups]

    user = None
    if subject:
        user = db.execute(select(User).where(User.subject == subject)).scalar_one_or_none()
    if user is None:
        # A username first seen from Keycloak that already exists locally: adopt it.
        user = db.execute(select(User).where(User.username == username)).scalar_one_or_none()
    if user is None:
        user = User(username=username)
        db.add(user)

    user.subject = subject or user.subject
    user.username = username
    user.display_name = claims.get("name") or claims.get("preferred_username") or username
    user.email = claims.get("email") or ""
    user.auth_source = SRC_KEYCLOAK
    user.is_active = True
    user.last_login_at = utcnow()
    db.flush()

    sync_keycloak_groups(db, user, raw_groups)
    db.commit()
    db.refresh(user)
    return user


# ---- programmatic tokens ---------------------------------------------------
_TOKEN_PREFIX = "agk_"          # "approval gate key"


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def new_token() -> tuple[str, str, str]:
    """Mint a token. Returns (full_token_shown_once, lookup_prefix, stored_hash)."""
    raw = secrets.token_urlsafe(32)
    return _TOKEN_PREFIX + raw, raw[:8], hash_token(raw)


def user_from_token(db, presented: str):
    """Resolve `Authorization: Bearer <token>` to the owning user, or None.

    A token acts AS its owner: it inherits their roles, so the same RBAC applies
    and a token can never exceed the person who minted it. Lookup is by an indexed
    prefix, then a constant-time hash compare.
    """
    from .models import ApiToken

    if not presented or not presented.startswith(_TOKEN_PREFIX):
        return None
    raw = presented[len(_TOKEN_PREFIX):]
    prefix = raw[:8]
    candidates = db.execute(
        select(ApiToken).where(ApiToken.prefix == prefix)).scalars().all()
    digest = hash_token(raw)
    for tok in candidates:
        if hmac.compare_digest(tok.token_hash or "", digest):
            if not tok.usable() or not tok.user or not tok.user.is_active:
                return None
            tok.last_used_at = utcnow()
            db.commit()
            return tok.user
    return None


# ---- request-scoped current user ------------------------------------------
# Requests the console makes on a timer, not because a human did anything. They
# must NOT count as activity, or the idle timeout can never fire while a tab is
# left open — which is exactly how a "session that never logs out" happens.
_PASSIVE_PATHS = ("/api/notifications", "/api/stream", "/api/auth/config",
                  "/healthz", "/metrics")

# Don't rewrite the cookie on every single request; a little coarseness is
# invisible to the user and avoids a Set-Cookie on every poll.
_SEEN_RESOLUTION_SECONDS = 30


def session_expired(sess, now: int, idle_minutes=None, absolute_hours=None) -> bool:
    """Has this session aged out, by inactivity or by total lifetime?

    Both windows are enforced here rather than left to the cookie: Starlette
    re-issues the session cookie on every response, so its max-age slides
    forward and would never be reached by an open console. The limits come from
    the runtime Settings store (default to the environment) when the caller
    supplies them.
    """
    if idle_minutes is None:
        idle_minutes = settings.SESSION_IDLE_MINUTES
    if absolute_hours is None:
        absolute_hours = settings.SESSION_ABSOLUTE_HOURS
    issued = sess.get("iat") or now
    seen = sess.get("seen") or issued

    absolute = absolute_hours * 3600
    if absolute and now - issued > absolute:
        return True

    idle = idle_minutes * 60
    return bool(idle and now - seen > idle)


def current_user(request: Request, db=Depends(get_db)):
    """The signed-in User, or None. Bound to the request's DB session.

    A session is honored only if every binding still holds:
      * the row id resolves to an active user, AND
      * the user's STABLE identity matches (so a reseed that reassigns row ids —
        or a renamed/replaced account — can't silently make you a different user),
      * the origin is permitted by the current AUTH_MODE,
      * neither the per-user nor the global session epoch has moved on,
      * it has not gone idle, and has not outlived the absolute cap.
    """
    # Programmatic clients present a Bearer token instead of a cookie. It takes
    # precedence: a browser never sends one, and a script never gets a session.
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return user_from_token(db, auth_header[7:].strip())

    sess = request.session
    uid = sess.get("uid")
    if not uid:
        return None
    user = db.get(User, uid)
    if not user or not user.is_active:
        return None
    # Stable-identity binding: the cookie names WHO, not just a row number.
    if sess.get("ident") != voter_key(user):
        return None
    if not settings.source_allowed(sess.get("auth_source", SRC_LOCAL)):
        return None
    # Force-logout epochs (per-user "sign out everywhere" + global generation).
    if sess.get("uep") != (user.session_epoch or 0):
        return None
    if sess.get("gep") != settings.SESSION_EPOCH:
        return None

    now = int(time.time())
    from . import settings_store
    if session_expired(sess, now,
                       idle_minutes=settings_store.get(db, "session.idle_minutes"),
                       absolute_hours=settings_store.get(db, "session.absolute_hours")):
        sess.clear()
        return None

    # Only a real interaction slides the idle window forward.
    if not request.url.path.startswith(_PASSIVE_PATHS):
        if now - (sess.get("seen") or 0) >= _SEEN_RESOLUTION_SECONDS:
            sess["seen"] = now
    return user


def require_user(user=Depends(current_user)):
    if not user:
        raise HTTPException(status_code=401, detail="login required")
    return user


def require(*permissions: str):
    """Dependency factory: the caller must hold at least one of `permissions`.

    Every guard in the service goes through here, so authorization is one
    question — "do you hold this permission?" — and never a role name. Roles are
    just the thing that carries permissions, and they are editable at runtime.
    """
    def dependency(user=Depends(require_user)):
        if not user.has(*permissions):
            raise HTTPException(
                status_code=403,
                detail="requires permission: " + " or ".join(permissions))
        return user
    return dependency


def start_session(request: Request, user: User, id_token: str = ""):
    now = int(time.time())
    request.session.clear()
    request.session["iat"] = now                        # absolute-lifetime anchor
    request.session["seen"] = now                       # idle-timeout anchor
    request.session["uid"] = user.id
    request.session["ident"] = voter_key(user)          # stable identity, not a row id
    request.session["auth_source"] = user.auth_source
    request.session["uep"] = user.session_epoch or 0    # per-user epoch at mint time
    request.session["gep"] = settings.SESSION_EPOCH     # global epoch at mint time
    if id_token:
        # Kept only to pass as id_token_hint on RP-initiated logout.
        request.session["id_token"] = id_token


def revoke_sessions(db, user: User):
    """Invalidate all of a user's existing sessions immediately (bump their epoch).
    Used on deactivation and by 'sign out everywhere'."""
    user.session_epoch = (user.session_epoch or 0) + 1
    db.commit()


def voter_key(user: User) -> str:
    """Stable identity for a vote: the OIDC subject when we have one."""
    return user.subject or f"local:{user.username}"
