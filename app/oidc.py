"""Keycloak (OIDC) authorization-code login.

Deliberately explicit rather than delegated to a framework helper, because of one
practical wrinkle: in docker-compose the browser reaches Keycloak on
`http://localhost:8081` while this container reaches it on `http://keycloak:8080`.

So we split the two directions:
  * back-channel (discovery, token exchange, JWKS) uses OIDC_ISSUER — the URL the
    service can reach,
  * front-channel (authorize, logout) is rewritten to OIDC_PUBLIC_ISSUER — the URL
    the browser can reach,
  * and the ID token's `iss` is accepted if it matches either.

With a single-URL Keycloak (any real deployment) leave OIDC_PUBLIC_ISSUER unset
and this all collapses to the ordinary case.
"""
import secrets
import time
from urllib.parse import urlencode

import httpx
from authlib.jose import JsonWebKey, JsonWebToken

from .config import settings

_DISCOVERY_TTL = 300      # seconds
_JWKS_TTL = 3600


class OIDCError(RuntimeError):
    """Any failure during the login handshake — surfaced on the login page."""


def new_state() -> str:
    return secrets.token_urlsafe(24)


class OIDCClient:
    def __init__(self):
        self._meta = None
        self._meta_at = 0.0
        self._jwks_cache = None
        self._jwks_at = 0.0

    # ---- discovery --------------------------------------------------------
    def _http(self):
        return httpx.Client(timeout=10.0, verify=settings.ADO_VERIFY_SSL)

    def metadata(self) -> dict:
        if self._meta and (time.time() - self._meta_at) < _DISCOVERY_TTL:
            return self._meta
        if not settings.OIDC_ISSUER:
            raise OIDCError("OIDC_ISSUER is not configured.")
        url = f"{settings.OIDC_ISSUER}/.well-known/openid-configuration"
        try:
            with self._http() as c:
                resp = c.get(url)
                resp.raise_for_status()
                self._meta = resp.json()
        except httpx.HTTPError as exc:
            raise OIDCError(f"Cannot reach Keycloak discovery at {url}: {exc}") from exc
        self._meta_at = time.time()
        return self._meta

    def _browser_url(self, endpoint: str) -> str:
        """Rewrite a discovery endpoint onto the browser-facing issuer."""
        meta_issuer = (self.metadata().get("issuer") or "").rstrip("/")
        public = settings.browser_issuer
        if meta_issuer and public and endpoint.startswith(meta_issuer):
            return public + endpoint[len(meta_issuer):]
        return endpoint

    def _accepted_issuers(self) -> set[str]:
        return {i.rstrip("/") for i in (
            settings.OIDC_ISSUER, settings.OIDC_PUBLIC_ISSUER,
            (self.metadata().get("issuer") or "")) if i}

    # ---- handshake --------------------------------------------------------
    def authorization_url(self, redirect_uri: str, state: str, nonce: str) -> str:
        params = {
            "client_id": settings.OIDC_CLIENT_ID,
            "response_type": "code",
            "scope": settings.OIDC_SCOPES,
            "redirect_uri": redirect_uri,
            "state": state,
            "nonce": nonce,
        }
        endpoint = self._browser_url(self.metadata()["authorization_endpoint"])
        return f"{endpoint}?{urlencode(params)}"

    def exchange_code(self, code: str, redirect_uri: str) -> dict:
        data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": settings.OIDC_CLIENT_ID,
        }
        if settings.OIDC_CLIENT_SECRET:
            data["client_secret"] = settings.OIDC_CLIENT_SECRET
        try:
            with self._http() as c:
                resp = c.post(self.metadata()["token_endpoint"], data=data)
        except httpx.HTTPError as exc:
            raise OIDCError(f"Token exchange failed: {exc}") from exc
        if resp.status_code >= 300:
            raise OIDCError(f"Token endpoint returned HTTP {resp.status_code}: {resp.text[:300]}")
        return resp.json()

    # ---- ID token ---------------------------------------------------------
    def jwks(self):
        if self._jwks_cache and (time.time() - self._jwks_at) < _JWKS_TTL:
            return self._jwks_cache
        try:
            with self._http() as c:
                resp = c.get(self.metadata()["jwks_uri"])
                resp.raise_for_status()
                self._jwks_cache = JsonWebKey.import_key_set(resp.json())
        except httpx.HTTPError as exc:
            raise OIDCError(f"Cannot fetch JWKS: {exc}") from exc
        self._jwks_at = time.time()
        return self._jwks_cache

    def claims_from_id_token(self, id_token: str, nonce: str) -> dict:
        """Verify signature, audience, expiry and nonce; return the claims."""
        algs = self.metadata().get("id_token_signing_alg_values_supported") or ["RS256"]
        try:
            claims = JsonWebToken(algs).decode(id_token, self.jwks())
        except Exception as exc:                       # bad signature / malformed
            raise OIDCError(f"ID token is not valid: {exc}") from exc

        if (claims.get("iss") or "").rstrip("/") not in self._accepted_issuers():
            raise OIDCError(f"ID token issuer {claims.get('iss')!r} is not trusted.")

        aud = claims.get("aud")
        aud = [aud] if isinstance(aud, str) else list(aud or [])
        if settings.OIDC_CLIENT_ID not in aud:
            raise OIDCError("ID token was not issued for this client.")

        if int(claims.get("exp", 0)) <= int(time.time()):
            raise OIDCError("ID token has expired.")

        if nonce and claims.get("nonce") != nonce:
            raise OIDCError("ID token nonce mismatch — possible replay.")

        return dict(claims)

    # ---- logout -----------------------------------------------------------
    def logout_url(self, post_logout_redirect: str, id_token_hint: str = "") -> str:
        endpoint = self.metadata().get("end_session_endpoint")
        if not endpoint:
            return post_logout_redirect
        params = {"post_logout_redirect_uri": post_logout_redirect,
                  "client_id": settings.OIDC_CLIENT_ID}
        if id_token_hint:
            params["id_token_hint"] = id_token_hint
        return f"{self._browser_url(endpoint)}?{urlencode(params)}"


client = OIDCClient()
