"""Reporting the final decision back to Azure DevOps.

The pipeline's gate is an "Invoke REST API" check running in async/callback mode:
Azure DevOps hands us plan coordinates and then waits. Once *every* stage of a run
has cleared (or the first rejection lands) we POST a TaskCompleted event to those
coordinates, which passes or fails the gate.

Two ways to run this without a real Azure DevOps server:
  * ADO_MOCK=true — nothing leaves the process, the call is only logged;
  * point the callback's `planUrl` at the standalone receiver in
    scripts/ado_callback_server.py — a real HTTP round trip, so the delivery path
    itself is exercised, not stubbed.

The outbound call is SSRF-guarded: the planUrl scheme must be http/https, and
its host must be in ADO_ALLOWED_CALLBACK_HOSTS when that is configured.
"""
import logging
from urllib.parse import urlparse

import httpx

from .config import settings

log = logging.getLogger("approval.ado")

REQUIRED_FIELDS = ("planUrl", "projectId", "hubName", "planId", "jobId", "taskInstanceId")


def validate_callback_url(plan_url: str) -> tuple[bool, str]:
    """SSRF guard for the outbound callback.

    The gate POSTs (with a bearer token) to `planUrl`, which comes from the intake
    payload. Even though intake is token-gated, we never call out to an arbitrary
    scheme, and — when ADO_ALLOWED_CALLBACK_HOSTS is configured — never to a host
    outside the allowlist. Returns (ok, reason).
    """
    parsed = urlparse(plan_url or "")
    if parsed.scheme not in ("http", "https"):
        return False, f"callback planUrl scheme {parsed.scheme or '(none)'!r} is not allowed"
    if not parsed.hostname:
        return False, "callback planUrl has no host"
    allow = settings.ADO_ALLOWED_CALLBACK_HOSTS
    if allow and parsed.hostname.lower() not in {h.lower() for h in allow}:
        return False, f"callback host {parsed.hostname!r} is not in ADO_ALLOWED_CALLBACK_HOSTS"
    return True, "ok"


def _redact(callback: dict) -> dict:
    """Never log the callback's bearer token."""
    safe = dict(callback or {})
    if safe.get("authToken"):
        safe["authToken"] = "***"
    return safe


def event_url(callback: dict) -> str:
    return (f"{str(callback['planUrl']).rstrip('/')}/{callback['projectId']}"
            f"/_apis/distributedtask/hubs/{callback['hubName']}"
            f"/plans/{callback['planId']}/events?api-version=2.0-preview.1")


def event_body(callback: dict, approved: bool) -> dict:
    return {
        "name": "TaskCompleted",
        "taskId": callback["taskInstanceId"],
        "jobId": callback["jobId"],
        "result": "succeeded" if approved else "failed",
    }


def send_decision(callback: dict, approved: bool) -> tuple[bool, str]:
    """Notify Azure DevOps of a run's outcome. Returns (delivered, detail)."""
    callback = callback or {}
    result = "succeeded" if approved else "failed"

    if settings.ADO_MOCK:
        log.info("[MOCK] would report result=%s to %s", result, _redact(callback))
        return True, f"mock: would report '{result}' to Azure DevOps"

    missing = [k for k in REQUIRED_FIELDS if not callback.get(k)]
    if missing:
        return False, f"callback is missing: {', '.join(missing)}"

    ok, reason = validate_callback_url(callback.get("planUrl", ""))
    if not ok:
        log.warning("refusing callback: %s", reason)
        return False, reason

    headers = {"Content-Type": "application/json"}
    if callback.get("authToken"):
        headers["Authorization"] = f"Bearer {callback['authToken']}"

    url = event_url(callback)
    try:
        resp = httpx.post(url, json=event_body(callback, approved), headers=headers,
                          timeout=settings.ADO_TIMEOUT_SECONDS, verify=settings.ADO_VERIFY_SSL)
    except httpx.HTTPError as exc:                      # network / TLS / timeout
        log.warning("ADO callback to %s failed: %s", url, exc)
        return False, f"callback failed: {exc}"

    if resp.status_code >= 300:
        log.warning("ADO callback to %s returned HTTP %s", url, resp.status_code)
        return False, f"Azure DevOps returned HTTP {resp.status_code}: {resp.text[:300]}"

    log.info("reported result=%s to %s", result, url)
    return True, f"reported '{result}' to Azure DevOps"
