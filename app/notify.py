"""Outbound notifications — tell people a build needs them, off the in-app bar.

Events (gated by NOTIFY_EVENTS):
  created     a build arrived at the gate
  stage_open  a stage opened for a group (its members should act)
  decided     a run finished (approved / rejected / expired / canceled)
  expiring    a pending run is close to its TTL

Each configured sink is best-effort and isolated: a failing Slack webhook must not
block the decision that triggered it. Everything runs through fire-and-forget with
its own try/except. Sinks: a generic JSON webhook, a Slack incoming webhook, and
SMTP email (each off unless configured).
"""
import logging
import smtplib
from email.message import EmailMessage

import httpx
from sqlalchemy import select

from . import settings_store
from .config import settings

log = logging.getLogger("approval.notify")


def _base_url():
    return settings.PUBLIC_BASE_URL


def _run_link(run):
    return f"{_base_url()}/runs/{run.id}"


def _enabled(event: str) -> bool:
    # Gate on the event allow-list; each sink then guards its own availability
    # (webhook URL / Slack URL / SMTP config), so email can be configured live.
    return event in settings.NOTIFY_EVENTS


_SUBJECTS = {
    "created": "New build at the gate",
    "stage_open": "Your approval is needed",
    "decided": "Build decided",
    "expiring": "Build expiring soon",
    "escalated": "Escalation — approval overdue",
    "sla_breached": "SLA breach",
    "rechecked": "Re-approval needed",
}


def _subject_for(event: str, run) -> str:
    what = f"{run.pipeline or run.repo} #{run.build_id}"
    return f"[Approval Gate] {_SUBJECTS.get(event, event)} — {what}"


def _text_for(event: str, run, stage=None, extra=None) -> str:
    what = f"{run.pipeline or run.repo} #{run.build_id} ({run.environment}/{run.branch})"
    if event == "created":
        return f"🛡️ New build at the gate: {what} — {run.policy_name}. {_run_link(run)}"
    if event == "stage_open":
        grp = stage.approver_role if stage else "?"
        name = stage.name if stage else "?"
        return (f"🔔 Approval needed — {what}: stage \"{name}\" awaits "
                f"{grp}. {_run_link(run)}")
    if event == "decided":
        return f"✅ {what} is {run.status}. {_run_link(run)}"
    if event == "expiring":
        return f"⏳ {what} is expiring soon — still {run.status}. {_run_link(run)}"
    if event == "escalated":
        role = (extra or {}).get("role", "?")
        name = stage.name if stage else "?"
        return (f"🚨 Escalation — {what}: stage \"{name}\" is overdue and now needs "
                f"{role}. {_run_link(run)}")
    if event == "sla_breached":
        return (f"⏰ SLA breach — {what} has passed its {run.sla_hours}h target with "
                f"no decision. {_run_link(run)}")
    if event == "rechecked":
        return (f"♻️ Re-approval needed — {what} changed after approvals began; its "
                f"stages have re-opened. {_run_link(run)}")
    return f"{event}: {what} {_run_link(run)}"


# ---- HTML email --------------------------------------------------------------
def _esc(s) -> str:
    return (str(s or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def html_email(title: str, body_html: str, button_text: str = "", url: str = "") -> str:
    """A branded, responsive HTML email. `body_html` may contain simple inline
    markup; `button_text`/`url` render a clickable call-to-action button (table-
    based, so it works in Outlook too)."""
    button = ""
    if button_text and url:
        button = (
            '<table role="presentation" cellpadding="0" cellspacing="0" '
            'style="margin:22px 0 4px;"><tr>'
            f'<td style="border-radius:8px;background:#2563eb;">'
            f'<a href="{_esc(url)}" target="_blank" '
            'style="display:inline-block;padding:12px 26px;font-size:14px;font-weight:600;'
            'color:#ffffff;text-decoration:none;border-radius:8px;">'
            f'{_esc(button_text)}</a></td></tr></table>')
    link_line = (f'<p style="margin:14px 0 0;font-size:12px;color:#94a3b8;word-break:break-all;">'
                 f'Or paste this link into your browser:<br>'
                 f'<a href="{_esc(url)}" style="color:#2563eb;">{_esc(url)}</a></p>') if url else ""
    return f"""\
<!doctype html>
<html><body style="margin:0;padding:0;background:#f1f5f9;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
         style="background:#f1f5f9;padding:24px 12px;font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
    <tr><td align="center">
      <table role="presentation" width="540" cellpadding="0" cellspacing="0"
             style="max-width:540px;width:100%;background:#ffffff;border:1px solid #e2e8f0;border-radius:14px;">
        <tr><td style="padding:18px 28px;border-bottom:1px solid #eef2f7;">
          <span style="font-size:17px;font-weight:700;color:#0f172a;">🛡️ Approval Gate</span>
        </td></tr>
        <tr><td style="padding:26px 28px;">
          <h1 style="margin:0 0 12px;font-size:18px;color:#0f172a;">{_esc(title)}</h1>
          <div style="font-size:14px;line-height:1.6;color:#334155;">{body_html}</div>
          {button}
          {link_line}
        </td></tr>
        <tr><td style="padding:16px 28px;border-top:1px solid #eef2f7;font-size:12px;color:#94a3b8;">
          Deployment approvals · you received this because you're involved in this build.
        </td></tr>
      </table>
    </td></tr>
  </table>
</body></html>"""


def _email_parts(event, run, stage, extra):
    """(title, body_html, button_text, url) for an event's HTML email."""
    what = f"{_esc(run.pipeline or run.repo)} #{_esc(run.build_id)}"
    ctx = f"{_esc(run.environment)} / {_esc(run.branch)}"
    url = _run_link(run)
    meta = f'<span style="color:#64748b;">({ctx})</span>'
    if event == "stage_open":
        name = _esc(stage.name if stage else "?")
        role = _esc(stage.approver_role if stage else "?")
        return ("Your approval is needed",
                f"<b>{what}</b> {meta} is waiting at the stage “{name}”, which the "
                f"<b>{role}</b> role clears. It needs your decision.", "Review build", url)
    if event == "created":
        return ("New build at the gate",
                f"<b>{what}</b> {meta} arrived at the gate under policy "
                f"<b>{_esc(run.policy_name)}</b>.", "Open build", url)
    if event == "decided":
        return (f"Build {_esc(run.status)}",
                f"<b>{what}</b> {meta} is now <b>{_esc(run.status)}</b>.", "View build", url)
    if event == "expiring":
        return ("Build expiring soon",
                f"<b>{what}</b> {meta} is still {_esc(run.status)} and close to its "
                f"expiry. Please act before it lapses.", "Review build", url)
    if event == "escalated":
        role = _esc((extra or {}).get("role", "?"))
        return ("Escalation — approval overdue",
                f"<b>{what}</b> {meta} has been waiting too long and now also needs the "
                f"<b>{role}</b> role.", "Review build", url)
    if event == "sla_breached":
        return ("SLA breach",
                f"<b>{what}</b> {meta} has passed its <b>{run.sla_hours}h</b> SLA target "
                f"without a decision.", "Review build", url)
    if event == "rechecked":
        return ("Re-approval needed",
                f"<b>{what}</b> {meta} changed after approvals began, so its stages have "
                f"re-opened. Earlier approvals no longer apply.", "Review build", url)
    return (event.replace("_", " ").title(), f"<b>{what}</b> {meta}", "Open build", url)


def _html_for(event, run, stage, extra) -> str:
    return html_email(*_email_parts(event, run, stage, extra))


def _payload(event, run, stage):
    return {
        "event": event,
        "run": {"id": run.id, "pipeline": run.pipeline, "buildId": run.build_id,
                "environment": run.environment, "branch": run.branch,
                "status": run.status, "policy": run.policy_name,
                "url": _run_link(run)},
        "stage": ({"name": stage.name, "role": stage.approver_role,
                   "minApprovals": stage.min_approvals} if stage else None),
    }


def _slack_message(event, run, text) -> dict:
    """A Slack payload. For a stage that's open — and when interactive approvals
    are configured — it carries Approve / Reject buttons that post back to
    /api/integrations/slack/interactions."""
    if event == "stage_open" and settings.SLACK_SIGNING_SECRET:
        return {
            "text": text,
            "blocks": [
                {"type": "section", "text": {"type": "mrkdwn", "text": text}},
                {"type": "actions", "elements": [
                    {"type": "button", "style": "primary",
                     "text": {"type": "plain_text", "text": "✓ Approve"},
                     "value": f"approve:{run.id}", "action_id": "approve"},
                    {"type": "button", "style": "danger",
                     "text": {"type": "plain_text", "text": "✕ Reject"},
                     "value": f"reject:{run.id}", "action_id": "reject"},
                ]},
            ],
        }
    return {"text": text}


def _post_json(url, body):
    try:
        with httpx.Client(timeout=settings.NOTIFY_TIMEOUT_SECONDS,
                          verify=settings.ADO_VERIFY_SSL) as c:
            c.post(url, json=body)
    except httpx.HTTPError as exc:
        log.warning("notify webhook %s failed: %s", url, exc)


def _env_smtp() -> dict:
    """Fallback SMTP config from the environment (used when no db is available)."""
    return {"host": settings.SMTP_HOST, "port": settings.SMTP_PORT,
            "user": settings.SMTP_USER, "password": settings.SMTP_PASSWORD,
            "starttls": settings.SMTP_STARTTLS, "from_addr": settings.NOTIFY_EMAIL_FROM}


def _send_email(subject, text, recipients, cfg=None, html=None):
    """Send via the effective SMTP config (from the Settings store, passed in as
    `cfg`), falling back to the environment when none is given. When `html` is
    given the message is multipart/alternative — clients show the HTML, and the
    plain `text` is the fallback."""
    cfg = cfg or _env_smtp()
    host, from_addr = cfg.get("host"), cfg.get("from_addr")
    if not (host and from_addr and recipients):
        return
    msg = EmailMessage()
    msg["From"] = from_addr
    msg["To"] = ", ".join(recipients)
    msg["Subject"] = subject
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    try:
        with smtplib.SMTP(host, cfg.get("port") or 587,
                          timeout=settings.NOTIFY_TIMEOUT_SECONDS) as s:
            if cfg.get("starttls"):
                s.starttls()
            if cfg.get("user"):
                s.login(cfg["user"], cfg.get("password") or "")
            s.send_message(msg)
    except Exception as exc:                       # SMTP has many failure modes
        log.warning("notify email failed: %s", exc)


def emit(event: str, run, stage=None, recipients=None, extra=None, smtp=None):
    """Fire an event to every configured sink. Never raises. `smtp` is the effective
    mail config (from the Settings store); email falls back to the environment."""
    try:
        if not _enabled(event):
            return
        text = _text_for(event, run, stage, extra)
        if settings.NOTIFY_WEBHOOK_URL:
            _post_json(settings.NOTIFY_WEBHOOK_URL, _payload(event, run, stage))
        if settings.NOTIFY_SLACK_WEBHOOK_URL:
            _post_json(settings.NOTIFY_SLACK_WEBHOOK_URL, _slack_message(event, run, text))
        if recipients:
            subject = _subject_for(event, run)
            _send_email(subject, text, recipients, smtp, html=_html_for(event, run, stage, extra))
    except Exception as exc:                       # belt and braces
        log.warning("notify emit(%s) failed: %s", event, exc)


# ---- per-recipient email (role holders, honouring their preferences) --------
def _wants_email(user, event, system_default: bool) -> bool:
    """Does this user want an email for this event? Per-user preference wins over
    the system default; a master email:false opts out of everything."""
    prefs = user.notify_prefs or {}
    if prefs.get("email") is False:
        return False
    events = prefs.get("events") or {}
    if event in events:
        return bool(events[event])
    return system_default


def _role_holder_emails(db, role_key: str, event: str) -> list[str]:
    """Emails of the active, role-holding users who want this event by email."""
    if not role_key:
        return []
    from .models import User
    system_default = bool(settings_store.get(db, f"notify.email.{event}"))
    out = set()
    for u in db.execute(select(User).where(User.is_active.is_(True))).scalars():
        if u.email and u.holds_role(role_key) and _wants_email(u, event, system_default):
            out.add(u.email)
    return sorted(out)


def _recipients_for(db, event, run, stage, extra):
    """Who should be emailed for this event — resolved from role membership."""
    if event == "stage_open":
        return _role_holder_emails(db, stage.approver_role if stage else "", event)
    if event == "escalated":
        role = (extra or {}).get("role") or (stage.approver_role if stage else "")
        return _role_holder_emails(db, role, event)
    if event in ("expiring", "sla_breached", "rechecked"):
        active = run.active_stage()
        return _role_holder_emails(db, active.approver_role if active else "", event)
    if event == "decided":
        default = bool(settings_store.get(db, "notify.email.decided"))
        if not default:
            return []
        addrs = {(run.triggered_by_email or "").strip()} - {""}
        return sorted(addrs)
    return []


def dispatch(db, event: str, run, stage=None, extra=None):
    """Emit an event, resolving the per-recipient email list from role membership
    and each user's notification preferences. The db-free `emit` still handles the
    webhook and Slack sinks; this adds targeted email. Never raises."""
    recipients = None
    try:
        recipients = _recipients_for(db, event, run, stage, extra)
    except Exception as exc:
        log.warning("notify recipients(%s) failed: %s", event, exc)
    smtp = None
    try:
        smtp = settings_store.smtp(db)
    except Exception:
        smtp = None
    emit(event, run, stage=stage, recipients=recipients, extra=extra, smtp=smtp)
