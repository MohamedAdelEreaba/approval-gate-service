"""The redirect-based parts of authentication.

Everything else the browser needs is JSON (see api.py) or the Angular app itself
(see spa.py). What stays here are the three endpoints that cannot be JSON because
the browser has to be *sent* somewhere: the Keycloak authorization-code flow and
logout. Their paths are well-known — the OIDC client's redirect URIs are
registered against them — so they keep living at the root.
"""
import logging
import secrets
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse

from . import oidc
from .config import settings
from .db import get_db
from .security import start_session, upsert_from_claims

log = logging.getLogger("approval.web")
router = APIRouter()


def _to_login(message: str = ""):
    """Back to the SPA's sign-in screen, carrying a reason it can display."""
    qs = "?" + urlencode({"error": message}) if message else ""
    return RedirectResponse(f"/login{qs}", status_code=303)


@router.get("/auth/login")
def auth_login(request: Request):
    """Kick off the Keycloak authorization-code flow."""
    if not settings.keycloak_enabled:
        return _to_login("Keycloak sign-in is not configured.")
    state, nonce = oidc.new_state(), oidc.new_state()
    request.session["oidc_state"] = state
    request.session["oidc_nonce"] = nonce
    try:
        url = oidc.client.authorization_url(
            f"{settings.PUBLIC_BASE_URL}/auth/callback", state, nonce)
    except oidc.OIDCError as exc:
        log.warning("OIDC start failed: %s", exc)
        return _to_login(str(exc))
    return RedirectResponse(url, status_code=302)


@router.get("/auth/callback")
def auth_callback(request: Request, code: str = "", state: str = "", error: str = "",
                  error_description: str = "", db=Depends(get_db)):
    if not settings.keycloak_enabled:
        return _to_login("Keycloak sign-in is not configured.")

    expected_state = request.session.pop("oidc_state", None)
    nonce = request.session.pop("oidc_nonce", "")

    if error:
        return _to_login(error_description or f"Keycloak returned: {error}")
    if not code or not expected_state or not secrets.compare_digest(state or "", expected_state):
        return _to_login("Login state did not match — please try again.")

    try:
        token = oidc.client.exchange_code(code, f"{settings.PUBLIC_BASE_URL}/auth/callback")
        id_token = token.get("id_token") or ""
        if not id_token:
            raise oidc.OIDCError("Keycloak did not return an id_token.")
        claims = oidc.client.claims_from_id_token(id_token, nonce)
    except oidc.OIDCError as exc:
        log.warning("OIDC callback failed: %s", exc)
        return _to_login(str(exc))

    user = upsert_from_claims(db, claims)
    start_session(request, user, id_token)
    log.info("login: %s (roles=%s)", user.username, ",".join(user.role_list()))
    # Land in the Angular console.
    return RedirectResponse("/", status_code=303)


@router.get("/logout")
def logout(request: Request):
    """Full sign-out, including the Keycloak SSO session when there is one."""
    id_token = request.session.get("id_token", "")
    request.session.clear()
    if settings.keycloak_enabled:
        try:
            return RedirectResponse(
                oidc.client.logout_url(f"{settings.PUBLIC_BASE_URL}/login", id_token),
                status_code=302)
        except oidc.OIDCError:
            pass                    # Keycloak unreachable — local logout still stands
    return RedirectResponse("/login", status_code=302)
