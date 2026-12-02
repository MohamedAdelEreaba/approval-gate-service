"""Encrypt secrets at rest — currently the Azure DevOps callback bearer token.

The callback token is stored in `approval_runs.callback` so a restart can still
report a decision. Storing it plaintext means anyone with DB or backup access can
complete a gate, so we encrypt it with Fernet (AES-128-CBC + HMAC).

The key comes from CALLBACK_ENC_KEY (a urlsafe-base64 32-byte Fernet key); if that
is unset we derive one from SECRET_KEY so the feature works out of the box — but a
dedicated, rotatable key is strongly preferred in production.
"""
import base64
import hashlib
import logging

from cryptography.fernet import Fernet, InvalidToken

from .config import settings

log = logging.getLogger("approval.crypto")

_PREFIX = "enc:v1:"


def _key() -> bytes:
    configured = (settings.CALLBACK_ENC_KEY or "").strip()
    if configured:
        return configured.encode()
    # Deterministic fallback derived from SECRET_KEY — usable, but a rotated
    # dedicated key is better. Fernet wants urlsafe-base64 of 32 bytes.
    digest = hashlib.sha256(("callback-enc:" + settings.SECRET_KEY).encode()).digest()
    return base64.urlsafe_b64encode(digest)


_fernet = Fernet(_key())


def encrypt(plaintext: str) -> str:
    """Encrypt a secret. Idempotent: an already-encrypted value is returned as-is."""
    if not plaintext or plaintext.startswith(_PREFIX):
        return plaintext or ""
    token = _fernet.encrypt(plaintext.encode()).decode()
    return _PREFIX + token


def decrypt(value: str) -> str:
    """Decrypt a value produced by `encrypt`. A plaintext (legacy) value passes
    through unchanged, so old rows still work."""
    if not value or not value.startswith(_PREFIX):
        return value or ""
    try:
        return _fernet.decrypt(value[len(_PREFIX):].encode()).decode()
    except InvalidToken:
        log.warning("callback token could not be decrypted (key rotated?) — treating as empty")
        return ""


def encrypt_callback(callback: dict) -> dict:
    """Return a copy of a callback dict with its authToken encrypted for storage."""
    cb = dict(callback or {})
    if cb.get("authToken"):
        cb["authToken"] = encrypt(cb["authToken"])
    return cb


def decrypt_callback(callback: dict) -> dict:
    """Return a copy of a stored callback dict with its authToken decrypted for use."""
    cb = dict(callback or {})
    if cb.get("authToken"):
        cb["authToken"] = decrypt(cb["authToken"])
    return cb


_CONFIG_SECRETS = ("password", "token")


def encrypt_callback_config(cfg: dict) -> dict:
    """Encrypt the secret fields of a per-policy webhook callback config for storage."""
    out = dict(cfg or {})
    for k in _CONFIG_SECRETS:
        if out.get(k):
            out[k] = encrypt(out[k])
    return out


def decrypt_callback_config(cfg: dict) -> dict:
    """Decrypt a stored callback config's secrets for use at send time."""
    out = dict(cfg or {})
    for k in _CONFIG_SECRETS:
        if out.get(k):
            out[k] = decrypt(out[k])
    return out
