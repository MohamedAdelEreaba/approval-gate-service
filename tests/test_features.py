"""Enhancement features: crypto, auditor, audit log, scheduler, notifications,
delegation, time-windows, dry-run, metrics, admin pagination."""
from datetime import time, timedelta

import pytest
from conftest import (R_USER_ADMIN, R_AUDITOR, R_LEAD, R_POLICY_ADMIN, R_SEC, check_body,
                      make_role, make_policy, make_user)

from app import permissions as perms
from app.config import settings
from app.models import (CB_FAILED, CB_SENT, ApprovalRun, AuditEvent, Decision,
                        Delegation)
from app.service import (can_act, cast_vote, deliver_callback, intake,
                         retry_due_callbacks, send_reminders, visible_run_ids)
from app.util import utcnow

ONE = [("Team lead", R_LEAD, 1)]


def _policy_run(db, **pol):
    make_policy(db, "std", ONE, environment="demoTest", priority=10, **pol)
    return intake(db, check_body())


# ---- callback token encryption ---------------------------------------------
def test_callback_token_roundtrips_and_is_stored_encrypted():
    from app.crypto import decrypt, decrypt_callback, encrypt, encrypt_callback
    assert decrypt(encrypt("s3cret")) == "s3cret"
    assert encrypt("s3cret").startswith("enc:")
    enc = encrypt_callback({"authToken": "abc", "planId": "p"})
    assert enc["authToken"].startswith("enc:") and enc["planId"] == "p"
    assert decrypt_callback(enc)["authToken"] == "abc"


def test_intake_stores_the_token_encrypted(db):
    run = intake(db, check_body(callback={
        "planUrl": "http://ado.invalid", "projectId": "P", "hubName": "build",
        "planId": "p1", "jobId": "j", "taskInstanceId": "t", "authToken": "topsecret"}))
    # what's persisted is ciphertext, not the token
    assert run.callback["authToken"].startswith("enc:")
    assert "topsecret" not in run.callback["authToken"]


def test_delivery_decrypts_before_sending(db, monkeypatch):
    from app import ado
    monkeypatch.setattr(settings, "ADO_MOCK", False)
    sent = {}
    monkeypatch.setattr(ado.httpx, "post",
                        lambda url, json=None, headers=None, **k: sent.update(headers=headers)
                        or type("R", (), {"status_code": 200, "text": ""})())
    make_policy(db, "std", ONE, environment="demoTest", priority=10)
    run = intake(db, check_body(callback={
        "planUrl": "http://ado.invalid", "projectId": "P", "hubName": "build",
        "planId": "p1", "jobId": "j", "taskInstanceId": "t", "authToken": "topsecret"}))
    lead = make_user(db, "lead", [R_LEAD])
    cast_vote(db, run, lead, True, "")
    assert sent["headers"]["Authorization"] == "Bearer topsecret"   # decrypted in flight


# ---- auditor role ----------------------------------------------------------
def test_auditor_sees_all_runs_but_cannot_approve(db):
    run = _policy_run(db)
    auditor = make_user(db, "aud", [R_AUDITOR])
    assert auditor.has(perms.AUDIT_VIEW) and auditor.sees_all_runs
    assert visible_run_ids(db, auditor) is None            # unrestricted view
    allowed, reason, _ = can_act(db, run, auditor)
    assert not allowed                                     # holds no approver role


def test_auditor_reads_everything_and_can_action_nothing(client):
    """The read-only observer: every view, no button anywhere."""
    login = lambda u: client.post("/api/login", json={"username": u, "password": u})
    login("auditor")
    assert client.get("/api/audit").status_code == 200
    assert client.get("/api/runs").status_code == 200
    assert client.get("/api/metrics/summary").status_code == 200
    # ...and nothing that changes state.
    assert client.get("/api/policies").status_code == 403
    assert client.get("/api/users").status_code == 403
    run_id = client.post("/api/checks", json=check_body(),
                         headers={"X-Gate-Token": "test-token"}).json()["id"]
    assert client.post(f"/api/runs/{run_id}/cancel", json={"note": ""}).status_code == 403
    assert client.post(f"/api/runs/{run_id}/callback/retry").status_code == 403


def test_role_separation_over_http(client):
    """Each administrator sees only their own domain."""
    login = lambda u: client.post("/api/login", json={"username": u, "password": u})

    login("admin")                       # user administrator
    assert client.get("/api/users").status_code == 200
    assert client.get("/api/policies").status_code == 403

    login("policyadmin")                 # policy administrator
    assert client.get("/api/policies").status_code == 200
    assert client.get("/api/users").status_code == 403
    assert client.get("/api/metrics/summary").status_code == 403

    login("queueadmin")                  # approver administrator
    assert client.get("/api/runs").status_code == 200
    assert client.get("/api/metrics/summary").status_code == 200
    assert client.get("/api/policies").status_code == 403
    assert client.get("/api/users").status_code == 403


# ---- audit log -------------------------------------------------------------
def test_decisions_write_audit_events(db):
    run = _policy_run(db)
    lead = make_user(db, "lead", [R_LEAD])
    cast_vote(db, run, lead, True, "looks good")
    actions = {e.action for e in db.query(AuditEvent).all()}
    assert "run.created" in actions
    assert "stage.approved" in actions
    assert "run.approved" in actions


def test_audit_csv_export(client):
    client.post("/api/checks", json=check_body(), headers={"X-Gate-Token": "test-token"})
    client.post("/api/login", json={"username": "auditor", "password": "auditor"})
    r = client.get("/api/audit.csv")
    assert r.status_code == 200
    assert "text/csv" in r.headers["content-type"]
    assert "action" in r.text.splitlines()[0]


# ---- scheduler tasks -------------------------------------------------------
def test_failed_callback_is_scheduled_and_retried(db, monkeypatch):
    from app import ado
    monkeypatch.setattr(settings, "ADO_MOCK", False)

    def boom(*a, **k):
        import httpx
        raise httpx.ConnectError("down")
    monkeypatch.setattr(ado.httpx, "post", boom)

    make_policy(db, "std", ONE, environment="demoTest", priority=10)
    run = intake(db, check_body())
    lead = make_user(db, "lead", [R_LEAD])
    cast_vote(db, run, lead, True, "")
    db.refresh(run)
    assert run.callback_state == CB_FAILED
    assert run.callback_next_retry_at is not None

    # make it due, and let the far end recover
    run.callback_next_retry_at = utcnow() - timedelta(seconds=1)
    db.commit()
    monkeypatch.setattr(settings, "ADO_MOCK", True)
    assert retry_due_callbacks(db) == 1
    db.refresh(run)
    assert run.callback_state == "mocked" and run.callback_next_retry_at is None


def test_reminders_fire_once_before_expiry(db, monkeypatch):
    monkeypatch.setattr(settings, "REMINDER_BEFORE_HOURS", 12)
    run = _policy_run(db)
    run.expires_at = utcnow() + timedelta(hours=1)         # within the window
    db.commit()
    assert send_reminders(db) == 1
    db.refresh(run)
    assert run.reminder_sent is True
    assert send_reminders(db) == 0                         # only once


# ---- outbound notifications ------------------------------------------------
def test_notifications_fire_on_events(db, monkeypatch):
    monkeypatch.setattr(settings, "NOTIFY_WEBHOOK_URL", "http://hook.invalid/x")
    monkeypatch.setattr(settings, "NOTIFY_EVENTS", ["created", "stage_open", "decided"])
    posted = []
    from app import notify
    monkeypatch.setattr(notify, "_post_json", lambda url, body: posted.append(body["event"]))

    make_policy(db, "std", ONE, environment="demoTest", priority=10)
    run = intake(db, check_body())                         # created + stage_open
    lead = make_user(db, "lead", [R_LEAD])
    cast_vote(db, run, lead, True, "")                     # decided
    assert "created" in posted and "stage_open" in posted and "decided" in posted


# ---- delegation ------------------------------------------------------------
def test_delegate_can_approve_on_behalf(db):
    run = _policy_run(db)
    lead = make_user(db, "lead", [R_LEAD])
    stand_in = make_user(db, "standin", [])                # no groups of their own
    db.add(Delegation(delegator_id=lead.id, delegate_id=stand_in.id,
                      starts_at=utcnow() - timedelta(hours=1),
                      ends_at=utcnow() + timedelta(hours=1)))
    db.commit()

    allowed, _, _ = can_act(db, run, stand_in)
    assert allowed                                         # inherits lead's group
    ok, _ = cast_vote(db, run, stand_in, True, "")
    assert ok and run.status == "approved"
    vote = db.query(Decision).filter_by(decision="approved").first()
    assert vote.username == "standin" and vote.on_behalf_of == lead.label()


def test_expired_delegation_grants_nothing(db):
    run = _policy_run(db)
    lead = make_user(db, "lead", [R_LEAD])
    stand_in = make_user(db, "standin", [])
    db.add(Delegation(delegator_id=lead.id, delegate_id=stand_in.id,
                      starts_at=utcnow() - timedelta(days=2),
                      ends_at=utcnow() - timedelta(days=1)))   # already ended
    db.commit()
    allowed, _, _ = can_act(db, run, stand_in)
    assert not allowed


def test_delegate_sees_the_delegators_runs(db):
    run = _policy_run(db)
    lead = make_user(db, "lead", [R_LEAD])
    stand_in = make_user(db, "standin", [])
    assert visible_run_ids(db, stand_in) == set()          # nothing yet
    db.add(Delegation(delegator_id=lead.id, delegate_id=stand_in.id,
                      starts_at=utcnow(), ends_at=utcnow() + timedelta(hours=2)))
    db.commit()
    assert run.id in visible_run_ids(db, stand_in)


# ---- time-window -----------------------------------------------------------
def test_window_blocks_outside_hours_but_admin_is_exempt(db, monkeypatch):
    # service binds window.is_open as `window_open` at import — patch that name.
    from app import service
    monkeypatch.setattr(service, "window_open", lambda w, now=None: False)
    run = _policy_run(db, window_enabled=True)
    lead = make_user(db, "lead", [R_LEAD])
    admin = make_user(db, "padmin", [R_POLICY_ADMIN])

    allowed, reason, _ = can_act(db, run, lead)
    assert not allowed and "window" in reason.lower()
    # Nobody bypasses the window any more — an administrator is not an approver
    # at all, so it fails for a different and stricter reason.
    allowed_admin, admin_reason, _ = can_act(db, run, admin)
    assert not allowed_admin and "not allow" in admin_reason


def test_window_open_allows_approval(db, monkeypatch):
    from app import service
    monkeypatch.setattr(service, "window_open", lambda w, now=None: True)
    run = _policy_run(db, window_enabled=True)
    lead = make_user(db, "lead", [R_LEAD])
    allowed, _, _ = can_act(db, run, lead)
    assert allowed


def test_window_evaluation():
    from app.window import is_open

    class W:
        window_enabled = True
        window_days = "0,1,2,3,4"        # Mon–Fri
        window_start = "09:00"
        window_end = "17:00"
        window_tz = "UTC"

    from datetime import datetime, timezone
    mon_noon = datetime(2026, 7, 20, 12, 0, tzinfo=timezone.utc)   # Monday
    sat_noon = datetime(2026, 7, 25, 12, 0, tzinfo=timezone.utc)   # Saturday
    mon_8am = datetime(2026, 7, 20, 8, 0, tzinfo=timezone.utc)
    assert is_open(W(), mon_noon) is True
    assert is_open(W(), sat_noon) is False                 # weekend
    assert is_open(W(), mon_8am) is False                  # before 09:00


# ---- dry-run ---------------------------------------------------------------
def test_policy_dryrun_reports_the_match(client):
    client.post("/api/login", json={"username": "policyadmin", "password": "policyadmin"})
    r = client.get("/api/policies/dry-run",
                   params={"pipeline": "app-a", "environment": "demoTest",
                           "branch": "test"}).json()
    assert "Demo App" in r["matched"]["name"]          # matched a seeded policy


# ---- metrics ---------------------------------------------------------------
def test_metrics_endpoint(client):
    client.post("/api/checks", json=check_body(), headers={"X-Gate-Token": "test-token"})
    r = client.get("/metrics")
    assert r.status_code == 200
    assert "approval_runs_total" in r.text
    assert "approval_active_stages" in r.text


# ---- admin pagination ------------------------------------------------------
def test_users_list_paginates_and_searches(client):
    client.post("/api/login", json={"username": "admin", "password": "admin"})
    names = [u["username"] for u in client.get("/api/users", params={"q": "sec"}).json()["items"]]
    assert "sec1" in names and "sec2" in names
    assert "relmgr" not in names                           # filtered out
