"""Password policy — one place that validates every local-account password.

Driven by the runtime settings (Settings → Password policy), so an admin tunes the
rules with no redeploy. Used by change-password, the reset flow, and admin user
creation / set-password, so the same rules apply everywhere a password is chosen.
"""
import re

from . import settings_store

# A short blocklist of the most obvious choices; the check is case-insensitive and
# also catches a few trivial variations.
_COMMON = {
    "password", "passw0rd", "password1", "123456", "12345678", "123456789",
    "qwerty", "abc123", "letmein", "admin", "administrator", "welcome",
    "iloveyou", "monkey", "dragon", "111111", "000000", "changeme", "secret",
}

_SYMBOL = re.compile(r"[^A-Za-z0-9]")


def requirements(db) -> list[str]:
    """Human-readable list of the active rules, for hints/messages."""
    out = [f"at least {settings_store.get(db, 'password.min_length')} characters"]
    if settings_store.get(db, "password.require_uppercase"):
        out.append("an uppercase letter")
    if settings_store.get(db, "password.require_lowercase"):
        out.append("a lowercase letter")
    if settings_store.get(db, "password.require_number"):
        out.append("a number")
    if settings_store.get(db, "password.require_symbol"):
        out.append("a symbol")
    return out


def validate(db, password: str, username: str = "") -> str | None:
    """Return an error message if `password` violates policy, else None."""
    pw = password or ""
    min_len = max(1, int(settings_store.get(db, "password.min_length") or 8))
    if len(pw) < min_len:
        return f"Password must be at least {min_len} characters."
    if settings_store.get(db, "password.require_uppercase") and not re.search(r"[A-Z]", pw):
        return "Password must contain an uppercase letter."
    if settings_store.get(db, "password.require_lowercase") and not re.search(r"[a-z]", pw):
        return "Password must contain a lowercase letter."
    if settings_store.get(db, "password.require_number") and not re.search(r"\d", pw):
        return "Password must contain a number."
    if settings_store.get(db, "password.require_symbol") and not _SYMBOL.search(pw):
        return "Password must contain a symbol."
    if (settings_store.get(db, "password.disallow_username") and username
            and username.strip().lower() in pw.lower()):
        return "Password must not contain your username."
    if settings_store.get(db, "password.disallow_common") and pw.strip().lower() in _COMMON:
        return "That password is too common — choose a less predictable one."
    return None
