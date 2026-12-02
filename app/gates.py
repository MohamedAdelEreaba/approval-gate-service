"""CI gate providers — how a finished run reports its decision back.

The run lifecycle (intake → stages → votes → decision) is CI-agnostic. Only the
*final* step is provider-specific: telling whatever is waiting on the gate whether
the build passed. Azure DevOps is the default (its async "Invoke REST API" check),
but the same decision drives any CI through a **generic signed webhook** — GitHub
Actions, GitLab, Jenkins, or a bespoke system.

The provider is named in the run's callback coordinates as `callback["provider"]`.
Legacy Azure DevOps payloads (which carry `planUrl` and friends but no `provider`)
are recognised automatically, so the existing contract is unchanged.

    azure_devops : POST a TaskCompleted event to the plan coordinates  (app/ado.py)
    webhook      : POST {externalKey, status, approved} to callback["url"]

Both share the SSRF guard and the "don't actually call out" switch (`ADO_MOCK`),
so a mock run behaves identically whichever provider a build chose.
"""
import base64
import json
import logging
from string import Template

import httpx

from . import ado
from .ado import validate_callback_url  # shared SSRF guard (scheme + host allowlist)
from .config import settings

log = logging.getLogger("approval.gates")

AZURE = "azure_devops"
WEBHOOK = "webhook"


def provider_for(callback: dict) -> str:
    """Resolve which provider a run's callback belongs to."""
    cb = callback or {}
    name = (cb.get("provider") or "").strip().lower()
    if name:
        return name
    # Back-compat: Azure DevOps plan coordinates but no explicit provider.
    if cb.get("planUrl"):
        return AZURE
    return settings.DEFAULT_GATE_PROVIDER


def _send_webhook(callback: dict, approved: bool) -> tuple[bool, str]:
    """Generic provider: POST the decision to an arbitrary CI callback URL.

    The receiving side gets a small, stable JSON body and (optionally) a bearer
    token, so any CI can gate on it. Same SSRF guard and mock switch as ADO.
    """
    callback = callback or {}
    result = "approved" if approved else "rejected"

    if settings.ADO_MOCK:
        log.info("[MOCK] would POST decision=%s to CI webhook", result)
        return True, f"mock: would POST '{result}' to the CI webhook"

    url = callback.get("url") or callback.get("callbackUrl") or ""
    if not url:
        return False, "webhook callback is missing 'url'"

    ok, reason = validate_callback_url(url)
    if not ok:
        log.warning("refusing webhook callback: %s", reason)
        return False, reason

    headers = {"Content-Type": "application/json"}
    if callback.get("authToken"):
        headers["Authorization"] = f"Bearer {callback['authToken']}"

    body = {
        "event": "approval.decision",
        "externalKey": callback.get("externalKey"),
        "status": result,
        "approved": approved,
    }
    try:
        resp = httpx.post(url, json=body, headers=headers,
                          timeout=settings.ADO_TIMEOUT_SECONDS, verify=settings.ADO_VERIFY_SSL)
    except httpx.HTTPError as exc:                      # network / TLS / timeout
        log.warning("webhook callback to %s failed: %s", url, exc)
        return False, f"callback failed: {exc}"

    if resp.status_code >= 300:
        log.warning("webhook callback to %s returned HTTP %s", url, resp.status_code)
        return False, f"CI webhook returned HTTP {resp.status_code}: {resp.text[:300]}"

    log.info("reported decision=%s to %s", result, url)
    return True, f"reported '{result}' to the CI webhook"


PROVIDERS = {
    AZURE: ado.send_decision,
    WEBHOOK: _send_webhook,
}


def send_decision(callback: dict, approved: bool) -> tuple[bool, str]:
    """Report a finished run's decision to its CI gate. Returns (delivered, detail)."""
    name = provider_for(callback)
    fn = PROVIDERS.get(name)
    if fn is None:
        return False, f"unknown gate provider {name!r} (known: {', '.join(sorted(PROVIDERS))})"
    return fn(callback, approved)


# ---- per-policy custom webhook (templated) ---------------------------------
def _render(template, context: dict):
    """$-substitute a string with the run context. Dollar syntax leaves JSON `{}`
    untouched. Non-strings pass through unchanged."""
    if not isinstance(template, str) or "$" not in template:
        return template
    try:
        return Template(template).safe_substitute(context)
    except (ValueError, KeyError):
        return template


def send_custom(config: dict, context: dict, approved: bool) -> tuple[bool, str]:
    """Deliver a decision to a policy-defined custom endpoint.

    `config` (secrets already decrypted): url, method, headers[{key,value}], payload
    ($-template), authType (none|basic|bearer), username, password, token. The URL,
    header values and payload are $-templated with `context` (the run's fields).
    Same SSRF guard and mock switch as the built-in providers.
    """
    config = config or {}
    result = "approved" if approved else "rejected"
    if settings.ADO_MOCK:
        log.info("[MOCK] would POST custom callback decision=%s", result)
        return True, f"mock: would call the custom gate ('{result}')"

    url = _render(config.get("url") or "", context)
    if not url:
        return False, "custom callback is missing a URL"
    ok, reason = validate_callback_url(url)
    if not ok:
        log.warning("refusing custom callback: %s", reason)
        return False, reason

    method = (config.get("method") or "POST").upper()
    headers = {"Content-Type": "application/json"}
    for h in (config.get("headers") or []):
        key = (h.get("key") or "").strip()
        if key:
            headers[key] = _render(h.get("value") or "", context)

    auth_type = (config.get("authType") or "none").lower()
    if auth_type == "basic" and (config.get("username") or config.get("password")):
        raw = f"{config.get('username','')}:{config.get('password','')}".encode()
        headers["Authorization"] = "Basic " + base64.b64encode(raw).decode()
    elif auth_type == "bearer" and config.get("token"):
        headers["Authorization"] = "Bearer " + str(config["token"])

    # Body: the rendered payload, else a small default JSON of the decision.
    payload = _render(config.get("payload") or "", context)
    kwargs = {"headers": headers, "timeout": settings.ADO_TIMEOUT_SECONDS,
              "verify": settings.ADO_VERIFY_SSL}
    if method != "GET":
        if payload:
            kwargs["content"] = payload.encode("utf-8")
        else:
            kwargs["json"] = {"externalKey": context.get("externalKey"),
                              "status": context.get("status"), "approved": approved}
    try:
        resp = httpx.request(method, url, **kwargs)
    except httpx.HTTPError as exc:
        log.warning("custom callback to %s failed: %s", url, exc)
        return False, f"callback failed: {exc}"
    if resp.status_code >= 300:
        log.warning("custom callback to %s returned HTTP %s", url, resp.status_code)
        return False, f"custom gate returned HTTP {resp.status_code}: {resp.text[:300]}"
    log.info("reported decision=%s to custom gate %s", result, url)
    return True, f"reported '{result}' to the custom gate"
