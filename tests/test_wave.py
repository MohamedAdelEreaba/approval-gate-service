"""The feature wave: tamper-evident audit, rate limiting, comments, auto-approve,
escalation, bulk actions, analytics, API tokens, my-approvals, SSE."""
import time

from conftest import R_LEAD, R_SEC, check_body, make_policy, make_user

from sqlalchemy import select

from app import audit
from app.config import settings
from app.models import ApprovalPolicy, ApprovalRun, AuditEvent, Comment
from app.service import cast_vote, intake, send_escalations
from app.util import utcnow


def login(client, username):
    r = client.post("/api/login", json={"username": username, "password": username})
    assert r.status_code == 200, r.text
    return client


def push(client, **kw):
    return client.post("/api/checks", json=check_body(**kw),
                       headers={"X-Gate-Token": "test-token"})


# ---- tamper-evident audit --------------------------------------------------
def test_audit_chain_is_intact_and_detects_tampering(db):
    for i in range(5):
        audit.record(db, "test.event", summary=f"event {i}", commit=True)
    assert audit.verify(db)["ok"] is True

    # Edit a row in the middle — the chain must break at that row.
    victim = db.execute(
        select(AuditEvent).order_by(AuditEvent.id).limit(1).offset(2)
    ).scalar_one()
    victim.summary = "tampered!"
    db.commit()
    result = audit.verify(db)
    assert result["ok"] is False
    assert result["brokenAt"] == victim.id


def test_audit_verify_endpoint(client):
    login(client, "auditor")
    body = client.get("/api/audit/verify").json()
    assert body["ok"] is True and "intact" in body["reason"]


# ---- login rate limiting ---------------------------------------------------
def test_repeated_bad_logins_get_locked_out(client, monkeypatch):
    from app import ratelimit
    ratelimit.reset()
    monkeypatch.setattr(settings, "LOGIN_MAX_ATTEMPTS", 3)

    for _ in range(3):
        r = client.post("/api/login", json={"username": "lead", "password": "wrong"})
        assert r.status_code == 401
    # Even the CORRECT password is now refused for the lockout window.
    locked = client.post("/api/login", json={"username": "lead", "password": "lead"})
    assert locked.status_code == 429
    assert "Retry-After" in locked.headers
    ratelimit.reset()


def test_a_good_login_clears_the_counter(client, monkeypatch):
    from app import ratelimit
    ratelimit.reset()
    monkeypatch.setattr(settings, "LOGIN_MAX_ATTEMPTS", 3)
    client.post("/api/login", json={"username": "lead", "password": "wrong"})
    client.post("/api/login", json={"username": "lead", "password": "wrong"})
    assert client.post("/api/login", json={"username": "lead", "password": "lead"}).status_code == 200
    # counter reset, so two more failures don't immediately lock
    client.post("/api/login", json={"username": "lead", "password": "wrong"})
    assert client.post("/api/login", json={"username": "lead", "password": "lead"}).status_code == 200
    ratelimit.reset()


# ---- comments --------------------------------------------------------------
def test_anyone_who_sees_a_run_can_comment(client):
    run_id = push(client).json()["id"]
    login(client, "lead")
    posted = client.post(f"/api/runs/{run_id}/comments", json={"body": "Looks safe to me"})
    assert posted.status_code == 201 and posted.json()["author"] == "Team Lead"

    thread = client.get(f"/api/runs/{run_id}/comments").json()["items"]
    assert [c["body"] for c in thread] == ["Looks safe to me"]

    assert client.post(f"/api/runs/{run_id}/comments", json={"body": "  "}).status_code == 400


# ---- risk-based auto-approve ----------------------------------------------
def test_low_risk_build_auto_approves(db):
    make_policy(db, "auto", [("Lead", R_LEAD, 1)], environment="demoTest",
                priority=10)
    policy = db.execute(select(ApprovalPolicy)).scalars().first()
    policy.auto_approve_enabled = True
    policy.auto_approve = {"maxServices": 1, "requireNoWorkItems": True, "branchPattern": ""}
    db.commit()

    # one service, no work items → passes straight through
    run = intake(db, check_body(key="a:1", environment="demoTest",
                                payload={"services": [{"name": "svc"}], "workItems": []}))
    assert run.status == "approved"
    actions = {e.action for e in db.query(AuditEvent).all()}
    assert "run.auto_approved" in actions


def test_higher_risk_build_still_needs_approval(db):
    make_policy(db, "auto2", [("Lead", R_LEAD, 1)], environment="demoTest",
                priority=10)
    p = db.execute(select(ApprovalPolicy)).scalars().first()
    p.auto_approve_enabled = True
    p.auto_approve = {"maxServices": 1, "requireNoWorkItems": True, "branchPattern": ""}
    db.commit()

    # two services → over the threshold, so it holds
    run = intake(db, check_body(key="b:1", environment="demoTest",
                                payload={"services": [{"name": "a"}, {"name": "b"}]}))
    assert run.status == "pending"


# ---- escalation ------------------------------------------------------------
def test_stage_escalates_after_the_window(db):
    make_policy(db, "esc", [("Lead", R_LEAD, 1)], environment="demoTest",
                priority=10)
    p = db.execute(select(ApprovalPolicy)).scalars().first()
    p.escalate_hours = 2
    p.escalate_role = "demo-approvers-releasemgr"
    db.commit()

    run = intake(db, check_body(key="e:1", environment="demoTest"))
    # not yet overdue
    assert send_escalations(db) == 0
    # backdate the stage activation past the window
    from datetime import timedelta
    run.stages[0].activated_at = utcnow() - timedelta(hours=3)
    db.commit()
    assert send_escalations(db) == 1
    db.refresh(run)
    assert run.escalated is True
    # doesn't fire twice
    assert send_escalations(db) == 0


# ---- bulk actions ----------------------------------------------------------
def test_bulk_approve_applies_per_run_rules(client):
    ids = [push(client, key=f"bulk:{i}").json()["id"] for i in range(3)]
    login(client, "lead")                       # team lead clears stage 1
    body = client.post("/api/runs/bulk/approve", json={"ids": ids}).json()
    assert body["applied"] == 3 and body["total"] == 3
    assert all(r["ok"] for r in body["results"])


def test_bulk_cancel_needs_the_permission(client):
    ids = [push(client, key="bc:1").json()["id"]]
    login(client, "lead")                       # no run.cancel
    assert client.post("/api/runs/bulk/cancel", json={"ids": ids}).status_code == 403
    login(client, "queueadmin")                 # has run.cancel
    assert client.post("/api/runs/bulk/cancel", json={"ids": ids}).json()["applied"] == 1


# ---- my-approvals inbox ----------------------------------------------------
def test_my_inbox_shows_only_what_i_can_act_on(client):
    push(client)                                # a test run: stage 1 = team lead
    login(client, "lead")
    mine = client.get("/api/runs/mine").json()
    assert mine["total"] == 1
    login(client, "relmgr")                     # not on the active stage
    assert client.get("/api/runs/mine").json()["total"] == 0


# ---- analytics -------------------------------------------------------------
def test_analytics_reports_percentiles_and_breakdowns(client):
    run_id = push(client).json()["id"]
    for who in ("lead", "sec1", "sec2", "relmgr"):
        login(client, who)
        client.post(f"/api/runs/{run_id}/approve", json={})
    login(client, "queueadmin")
    a = client.get("/api/analytics").json()
    assert a["completed"] >= 1
    assert set(a["completionSeconds"]) == {"p50", "p90", "p99", "avg", "max"}
    assert a["byPolicy"] and a["byApprover"]


# ---- API tokens ------------------------------------------------------------
def test_a_token_acts_as_its_owner(client):
    login(client, "lead")
    minted = client.post("/api/tokens", json={"name": "ci"}).json()
    assert minted["token"].startswith("agk_")
    token = minted["token"]

    # a fresh client with no cookie, only the bearer token, is that user
    from fastapi.testclient import TestClient

    from app.main import app
    bot = TestClient(app)
    me = bot.get("/api/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200 and me.json()["username"] == "lead"

    # it inherits the owner's permissions (lead can approve, cannot manage users)
    assert bot.get("/api/users", headers={"Authorization": f"Bearer {token}"}).status_code == 403

    # revoking it kills access immediately
    tid = client.get("/api/tokens").json()["items"][0]["id"]
    client.delete(f"/api/tokens/{tid}")
    assert bot.get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_a_bad_token_is_unauthorized(client):
    from fastapi.testclient import TestClient

    from app.main import app
    bot = TestClient(app)
    assert bot.get("/api/me", headers={"Authorization": "Bearer agk_nope"}).status_code == 401


# ---- generic CI gate abstraction -------------------------------------------
def test_provider_resolves_from_callback():
    from app import gates
    # Azure DevOps recognised from its plan coordinates, no explicit provider.
    assert gates.provider_for({"planUrl": "http://ado"}) == gates.AZURE
    # An explicit provider wins.
    assert gates.provider_for({"provider": "webhook", "url": "http://ci"}) == gates.WEBHOOK
    # Empty falls back to the configured default (azure_devops out of the box).
    assert gates.provider_for({}) == settings.DEFAULT_GATE_PROVIDER


def test_a_webhook_gate_gets_the_decision(db, monkeypatch):
    """A build can target a generic CI via a signed webhook instead of Azure DevOps."""
    from app import gates
    monkeypatch.setattr(settings, "ADO_MOCK", False)
    sent = {}
    monkeypatch.setattr(gates.httpx, "post",
                        lambda url, json=None, headers=None, **k:
                        sent.update(url=url, body=json, headers=headers)
                        or type("R", (), {"status_code": 200, "text": ""})())

    make_policy(db, "std", [("Lead", R_LEAD, 1)], environment="demoTest", priority=10)
    run = intake(db, check_body(key="wh:1", environment="demoTest", callback={
        "provider": "webhook", "url": "http://ci.invalid/cb",
        "authToken": "topsecret", "externalKey": "wh:1"}))
    from conftest import make_user
    cast_vote(db, run, make_user(db, "lead", [R_LEAD]), True, "")

    assert sent["url"] == "http://ci.invalid/cb"
    assert sent["body"] == {"event": "approval.decision", "externalKey": "wh:1",
                            "status": "approved", "approved": True}
    assert sent["headers"]["Authorization"] == "Bearer topsecret"   # decrypted in flight
    db.refresh(run)
    assert run.callback_state == "sent"


def test_unknown_provider_is_reported_not_crashed(db, monkeypatch):
    from app import gates
    monkeypatch.setattr(settings, "ADO_MOCK", False)
    ok, detail = gates.send_decision({"provider": "jenkins-mars"}, True)
    assert ok is False and "unknown gate provider" in detail
