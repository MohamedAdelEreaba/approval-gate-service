"""Chat integrations — approve a build without opening the console.

Currently Slack, via a Slack app with Interactivity enabled pointing at
``/api/integrations/slack/interactions``. When a stage opens, the outbound
message (see notify.py) carries Approve / Reject buttons; a click posts here,
which:

  1. verifies Slack's request signature (HMAC over ``v0:ts:body`` with the
     signing secret) and rejects anything older than five minutes (replay);
  2. resolves WHO clicked to an app account by their Slack email
     (``users.info``, needs the bot token) — a chat identity is not an app
     identity, so this mapping is the crux;
  3. casts the vote through the SAME ``cast_vote`` the console uses, so every
     permission, separation-of-duties and window rule applies unchanged.

Microsoft Teams follows the same shape (an actionable message card with an
HMAC-signed outgoing webhook); the outbound half is generic, the inbound
verification differs and is left as a documented extension.
"""
import hashlib
import hmac
import json
import logging
import time

import httpx
from fastapi import APIRouter, Depends, Request
from sqlalchemy import select

from .config import settings
from .db import get_db
from .models import ApprovalRun, User
from .service import cast_vote

log = logging.getLogger("approval.integrations")
router = APIRouter(prefix="/api/integrations", tags=["integrations"])


def _valid_slack_signature(secret: str, timestamp: str, body: bytes,
                           signature: str) -> bool:
    try:
        if abs(time.time() - int(timestamp)) > 300:        # 5-minute replay window
            return False
    except (TypeError, ValueError):
        return False
    base = b"v0:" + timestamp.encode() + b":" + body
    expected = "v0=" + hmac.new(secret.encode(), base, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature or "")


def _slack_email(slack_user_id: str) -> str:
    """Look up a Slack user's email via the bot token, or "" if unavailable."""
    if not settings.SLACK_BOT_TOKEN or not slack_user_id:
        return ""
    try:
        with httpx.Client(timeout=8.0, verify=settings.ADO_VERIFY_SSL) as c:
            r = c.get("https://slack.com/api/users.info",
                      params={"user": slack_user_id},
                      headers={"Authorization": f"Bearer {settings.SLACK_BOT_TOKEN}"})
        data = r.json()
        if data.get("ok"):
            return (data["user"].get("profile", {}).get("email") or "").strip().lower()
    except Exception as exc:                                 # network / shape issues
        log.warning("slack users.info failed: %s", exc)
    return ""


def _ephemeral(text: str) -> dict:
    return {"response_type": "ephemeral", "replace_original": False, "text": text}


@router.post("/slack/interactions", summary="Slack button clicks (Approve / Reject)")
async def slack_interactions(request: Request, db=Depends(get_db)):
    if not settings.SLACK_SIGNING_SECRET:
        return _ephemeral("Slack approvals are not configured on this server.")

    raw = await request.body()
    if not _valid_slack_signature(
            settings.SLACK_SIGNING_SECRET,
            request.headers.get("x-slack-request-timestamp", ""),
            raw, request.headers.get("x-slack-signature", "")):
        # 200 with a message rather than 401: Slack shows the text to the user.
        return _ephemeral("Signature check failed — the request was not trusted.")

    # Interactive payloads arrive form-encoded as payload=<json>.
    form = await request.form()
    try:
        payload = json.loads(form.get("payload") or "{}")
        action = payload["actions"][0]
        kind, run_id = action["value"].split(":", 1)      # "approve:7"
        run_id = int(run_id)
        slack_user = payload.get("user", {}).get("id", "")
    except (KeyError, IndexError, ValueError):
        return _ephemeral("That action wasn't understood.")

    if kind not in ("approve", "reject"):
        return _ephemeral("Unknown action.")

    email = _slack_email(slack_user)
    if not email:
        return _ephemeral(
            "Couldn't match your Slack account to an Approval Gate user. "
            "Open the console to act on this build.")

    user = db.execute(
        select(User).where(User.email.ilike(email))).scalars().first()
    if not user or not user.is_active:
        return _ephemeral(f"No active Approval Gate account for {email}.")

    run = db.get(ApprovalRun, run_id)
    if not run:
        return _ephemeral("That build is no longer at the gate.")

    ok, msg = cast_vote(db, run, user, kind == "approve", note="via Slack")
    if not ok:
        return _ephemeral(f"Couldn't {kind}: {msg}")
    return {"response_type": "in_channel", "replace_original": False,
            "text": f":white_check_mark: {user.label()} {kind}d "
                    f"{run.pipeline} #{run.build_id} — {msg}"}
