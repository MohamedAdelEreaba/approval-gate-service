"""Runtime settings — configuration an admin changes in the UI, not the environment.

A small **registry** below defines what's known: each setting's key, type, default,
group and description. The `settings` table only holds values that differ from the
coded default, so the Settings screen is governed and audited without a redeploy.

Integration config (SMTP, Active Directory) lives here too, defaulting to the
deployment environment (`app/config.py`) — so it works out of the box from env vars,
and an operator can override any of it from the UI. **Secrets** (passwords) are
stored encrypted and never returned by the API; the effective value is decrypted
only where the app actually needs it.

Truly security-critical config (SECRET_KEY, DATABASE_URL, OIDC/auth) stays in the
environment and is not exposed here.

    get(db, key)      -> the effective value (DB override, else registry default)
    all_effective(db) -> {key: value} for everything
    set(db, key, val) -> validate + persist (+ encrypt secrets)
    smtp(db) / ad(db) -> effective integration config dicts
"""
from .config import settings as _env
from .crypto import decrypt, encrypt
from .models import Setting

BOOL, INT, STR, SECRET = "bool", "int", "string", "secret"

# key, group, type, default, label, description
REGISTRY = [
    # -- notification defaults (per-user preferences override these) -----------
    ("notify.email.stage_open", "Notifications", BOOL, True,
     "Email approvers when their stage opens",
     "Send an email to the holders of a stage's role the moment it becomes their turn."),
    ("notify.email.decided", "Notifications", BOOL, False,
     "Email on final decision",
     "Email participants when a build is approved or rejected."),
    ("notify.email.escalated", "Notifications", BOOL, True,
     "Email on escalation",
     "Email the fallback role when a stage is overdue and escalates."),
    ("notify.email.expiring", "Notifications", BOOL, False,
     "Email when a build is expiring",
     "Email approvers when a pending build is close to its TTL."),
    ("notify.email.sla_breached", "Notifications", BOOL, True,
     "Email on SLA breach",
     "Alert when a build passes its SLA target without a decision."),

    # -- SLA -------------------------------------------------------------------
    ("sla.default_hours", "SLA", INT, 0,
     "Default SLA target (hours)",
     "Applied to any policy that doesn't set its own SLA. 0 disables SLA tracking by default."),

    # -- governance ------------------------------------------------------------
    ("policy.require_change_approval", "Governance", BOOL, False,
     "Require a second admin to approve policy changes",
     "When on, editing/creating/deleting a policy raises a change request that "
     "another policy administrator must approve before it takes effect (four-eyes)."),
    ("reapproval.on_change", "Governance", BOOL, True,
     "Re-approve when a pending build changes",
     "If a build is re-submitted with a different payload while still pending, "
     "clear the approvals collected so far and re-open its stages."),

    # -- password policy -------------------------------------------------------
    ("password.min_length", "Password policy", INT, 8,
     "Minimum length",
     "Fewest characters a local-account password may have."),
    ("password.require_uppercase", "Password policy", BOOL, False,
     "Require an uppercase letter", "Password must contain at least one A–Z."),
    ("password.require_lowercase", "Password policy", BOOL, False,
     "Require a lowercase letter", "Password must contain at least one a–z."),
    ("password.require_number", "Password policy", BOOL, False,
     "Require a number", "Password must contain at least one digit."),
    ("password.require_symbol", "Password policy", BOOL, False,
     "Require a symbol", "Password must contain at least one non-alphanumeric character."),
    ("password.disallow_username", "Password policy", BOOL, True,
     "Disallow the username in the password",
     "Reject a password that contains the account's username."),
    ("password.disallow_common", "Password policy", BOOL, True,
     "Block very common passwords",
     "Reject obvious choices like ‘password’, ‘123456’, ‘qwerty’, ‘admin’."),

    # -- sessions & lockout ----------------------------------------------------
    ("login.max_attempts", "Sessions & lockout", INT, lambda: _env.LOGIN_MAX_ATTEMPTS,
     "Failed logins before lockout",
     "Wrong-password attempts (per IP + username) before sign-in is refused. 0 disables."),
    ("login.lockout_minutes", "Sessions & lockout", INT, lambda: _env.LOGIN_LOCKOUT_MINUTES,
     "Lockout duration (minutes)", "How long a locked account stays refused."),
    ("session.idle_minutes", "Sessions & lockout", INT, lambda: _env.SESSION_IDLE_MINUTES,
     "Idle timeout (minutes)",
     "Sign someone out after this long with no activity. 0 disables."),
    ("session.absolute_hours", "Sessions & lockout", INT, lambda: _env.SESSION_ABSOLUTE_HOURS,
     "Maximum session lifetime (hours)",
     "Hard ceiling on a session's total life, however active. 0 disables."),

    # -- email (SMTP) integration — defaults from the environment --------------
    ("smtp.host", "Email (SMTP)", STR, lambda: _env.SMTP_HOST,
     "SMTP host", "Mail server hostname. Empty disables outbound email."),
    ("smtp.port", "Email (SMTP)", INT, lambda: _env.SMTP_PORT,
     "SMTP port", "587 for STARTTLS, 465 for SSL, 25/1025 for a plain relay."),
    ("smtp.user", "Email (SMTP)", STR, lambda: _env.SMTP_USER,
     "SMTP username", "Leave blank for an unauthenticated relay."),
    ("smtp.password", "Email (SMTP)", SECRET, lambda: _env.SMTP_PASSWORD,
     "SMTP password", "Stored encrypted. Leave blank to keep the current value."),
    ("smtp.starttls", "Email (SMTP)", BOOL, lambda: _env.SMTP_STARTTLS,
     "Use STARTTLS", "Upgrade the connection to TLS (off for plain dev relays like MailHog)."),
    ("smtp.from", "Email (SMTP)", STR, lambda: _env.NOTIFY_EMAIL_FROM,
     "From address", "Sender address. Email is sent only when both host and from are set."),

    # -- Active Directory (LDAP) integration — defaults from the environment ----
    ("ad.enabled", "Active Directory", BOOL, lambda: _env.AD_ENABLED,
     "Active Directory enabled", "Marks AD as in use (drives this panel and future direct bind)."),
    ("ad.host", "Active Directory", STR, lambda: _env.AD_HOST,
     "AD host", "Domain controller host, e.g. dc01.corp.example.com."),
    ("ad.port", "Active Directory", INT, lambda: _env.AD_PORT,
     "AD port", "389 for LDAP, 636 for LDAPS."),
    ("ad.use_ssl", "Active Directory", BOOL, lambda: _env.AD_USE_SSL,
     "Use LDAPS", "Encrypt the LDAP connection (port 636)."),
    ("ad.base_dn", "Active Directory", STR, lambda: _env.AD_BASE_DN,
     "Base DN", "Search base, e.g. DC=corp,DC=example,DC=com."),
    ("ad.bind_dn", "Active Directory", STR, lambda: _env.AD_BIND_DN,
     "Bind DN", "Read-only service account used for lookups."),
    ("ad.bind_password", "Active Directory", SECRET, lambda: _env.AD_BIND_PASSWORD,
     "Bind password", "Stored encrypted. Leave blank to keep the current value."),
    ("ad.user_filter", "Active Directory", STR, lambda: _env.AD_USER_FILTER,
     "User filter", "How a username maps to a directory entry."),
    ("ad.group_attr", "Active Directory", STR, lambda: _env.AD_GROUP_ATTR,
     "Group attribute", "Attribute/claim carrying group membership."),
]

_BY_KEY = {r[0]: r for r in REGISTRY}


def _coerce(kind: str, value):
    if kind == BOOL:
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)
    if kind == INT:
        try:
            return int(value)
        except (TypeError, ValueError):
            return 0
    return "" if value is None else str(value)


def _resolve(dflt):
    """A registry default may be a value or a zero-arg callable (used for the
    env-backed integration/security settings, so the default tracks the current
    environment rather than a snapshot taken at import)."""
    return dflt() if callable(dflt) else dflt


def _kind(key: str) -> str:
    row = _BY_KEY.get(key)
    return row[2] if row else STR


def is_secret(key: str) -> bool:
    """Whether a setting holds a secret (password) — never log or return its value."""
    row = _BY_KEY.get(key)
    return bool(row) and row[2] == SECRET


def default(key: str):
    row = _BY_KEY.get(key)
    return _resolve(row[3]) if row else None


def _record(db, key):
    return db.query(Setting).filter(Setting.key == key).one_or_none() \
        if hasattr(db, "query") else None


def get(db, key: str):
    """Effective value: the stored override if present, else the coded default.
    Secrets are decrypted here for internal use — never expose this to the API."""
    row = _BY_KEY.get(key)
    if row is None:
        return None
    kind = row[2]
    rec = _record(db, key)
    if rec is not None and isinstance(rec.value, dict) and "v" in rec.value:
        stored = rec.value["v"]
        return decrypt(stored) if kind == SECRET else _coerce(kind, stored)
    dflt = _resolve(row[3])
    return dflt if kind == SECRET else _coerce(kind, dflt)


def is_set(db, key: str) -> bool:
    """Whether an effective (non-empty) value exists — used to report secrets."""
    val = get(db, key)
    return bool(val) if isinstance(val, str) else val is not None


def all_effective(db) -> dict:
    return {r[0]: get(db, r[0]) for r in REGISTRY}


def catalogue(db) -> list[dict]:
    """The registry with each setting's current value, for the UI. A secret's
    value is never returned — only whether one is set."""
    out = []
    for key, group, kind, dflt, label, desc in REGISTRY:
        item = {"key": key, "group": group, "type": kind, "label": label,
                "description": desc}
        if kind == SECRET:
            item["value"] = ""
            item["default"] = ""
            item["secretSet"] = is_set(db, key)
        else:
            item["value"] = get(db, key)
            item["default"] = _resolve(dflt)
        out.append(item)
    return out


def set(db, key: str, value, actor: str = "") -> None:
    row = _BY_KEY.get(key)
    if row is None:
        raise KeyError(key)
    kind = row[2]
    if kind == SECRET:
        # A blank secret means "leave it unchanged" — don't wipe a stored password.
        if value is None or str(value) == "":
            return
        stored = encrypt(str(value))
    else:
        stored = _coerce(kind, value)
    rec = _record(db, key)
    if rec is None:
        rec = Setting(key=key)
        db.add(rec)
    rec.value = {"v": stored}
    rec.updated_by = actor


# ---- effective integration config -----------------------------------------
def smtp(db) -> dict:
    return {
        "host": get(db, "smtp.host"), "port": get(db, "smtp.port"),
        "user": get(db, "smtp.user"), "password": get(db, "smtp.password"),
        "starttls": get(db, "smtp.starttls"), "from_addr": get(db, "smtp.from"),
    }


def ad(db) -> dict:
    return {
        "enabled": get(db, "ad.enabled"), "host": get(db, "ad.host"),
        "port": get(db, "ad.port"), "useSsl": get(db, "ad.use_ssl"),
        "baseDn": get(db, "ad.base_dn"), "bindDn": get(db, "ad.bind_dn"),
        "bindPasswordSet": is_set(db, "ad.bind_password"),
        "userFilter": get(db, "ad.user_filter"), "groupAttr": get(db, "ad.group_attr"),
    }
