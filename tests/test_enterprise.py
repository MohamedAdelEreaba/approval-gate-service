"""Enterprise wave: settings, change-freeze, SLA, re-approval, account
self-service, notification prefs, four-eyes policy changes, policy-as-code."""
from datetime import timedelta

from conftest import R_LEAD, R_SEC, check_body, make_policy, make_user

from sqlalchemy import select

from app import settings_store
from app.models import ACTIVE, APPROVED, FreezeWindow, PasswordReset, User
from app.service import can_act, cast_vote, check_sla_breaches, intake
from app.util import utcnow


def login(client, username):
    r = client.post("/api/login", json={"username": username, "password": username})
    assert r.status_code == 200, r.text
    return client


def push(client, **kw):
    return client.post("/api/checks", json=check_body(**kw),
                       headers={"X-Gate-Token": "test-token"})


# ---- runtime settings ------------------------------------------------------
def test_settings_catalogue_and_update(client):
    login(client, "admin")                       # user-admin holds settings.manage
    cat = client.get("/api/settings").json()["items"]
    assert any(s["key"] == "sla.default_hours" for s in cat)
    r = client.put("/api/settings", json={"key": "password.min_length", "value": 12})
    assert r.status_code == 200 and r.json()["value"] == 12
    # unknown key is rejected
    assert client.put("/api/settings", json={"key": "nope", "value": 1}).status_code == 404


def test_settings_need_the_permission(client):
    login(client, "lead")
    assert client.get("/api/settings").status_code == 403


def test_integration_config_is_editable_and_secrets_are_write_only(client):
    login(client, "admin")
    cat = {s["key"]: s for s in client.get("/api/settings").json()["items"]}
    # SMTP + AD are now editable settings, not just env.
    assert "smtp.host" in cat and "ad.base_dn" in cat
    pw = cat["smtp.password"]
    assert pw["type"] == "secret" and pw["value"] == "" and pw["secretSet"] is False

    # Setting the SMTP host from the UI enables the forgot-password flow.
    client.put("/api/settings", json={"key": "smtp.host", "value": "mail.example.com"})
    assert client.get("/api/auth/config").json()["forgotPasswordEnabled"] is True

    # A secret is stored but never returned; a blank re-save keeps it.
    resp = client.put("/api/settings", json={"key": "smtp.password", "value": "s3cr3tPW"})
    assert resp.json()["value"] == ""                   # PUT response never echoes it
    after = {s["key"]: s for s in client.get("/api/settings").json()["items"]}
    assert after["smtp.password"]["secretSet"] is True
    assert after["smtp.password"]["value"] == ""        # catalogue never returns it

    # …and the secret must not appear anywhere in the audit trail.
    login(client, "auditor")                            # audit.view lives here
    audit = client.get("/api/audit", params={"action": "settings.updated"}).json()
    assert not any("s3cr3tPW" in (e.get("summary") or "") for e in audit["items"])
    assert any("secret" in (e.get("summary") or "") for e in audit["items"])


def test_smtp_secret_is_encrypted_at_rest_and_decrypted_for_use(db):
    from app import settings_store
    from app.models import Setting
    settings_store.set(db, "smtp.host", "mail.example.com")
    settings_store.set(db, "smtp.password", "topsecret")
    db.commit()
    # effective config decrypts the secret for the app's own use
    cfg = settings_store.smtp(db)
    assert cfg["host"] == "mail.example.com" and cfg["password"] == "topsecret"
    assert settings_store.is_set(db, "smtp.password") is True
    # but the stored value on disk is ciphertext, not the plaintext
    row = db.query(Setting).filter(Setting.key == "smtp.password").one()
    assert "topsecret" not in str(row.value)


# ---- change-freeze ---------------------------------------------------------
def test_change_freeze_pauses_approvals(db):
    make_policy(db, "std", [("Lead", R_LEAD, 1)], environment="demoTest", priority=10)
    run = intake(db, check_body(environment="demoTest"))
    lead = make_user(db, "lead", [R_LEAD])
    assert can_act(db, run, lead)[0] is True

    db.add(FreezeWindow(name="Year-end freeze", starts_at=utcnow() - timedelta(hours=1),
                        ends_at=utcnow() + timedelta(hours=2), environment_pattern="*",
                        enabled=True))
    db.commit()
    allowed, reason, _ = can_act(db, run, lead)
    assert allowed is False and "freeze" in reason.lower()


def test_freeze_only_matches_its_environment(db):
    make_policy(db, "std", [("Lead", R_LEAD, 1)], environment="demoTest", priority=10)
    run = intake(db, check_body(environment="demoTest"))
    lead = make_user(db, "lead", [R_LEAD])
    db.add(FreezeWindow(name="Prod only", starts_at=utcnow() - timedelta(hours=1),
                        ends_at=utcnow() + timedelta(hours=2),
                        environment_pattern="prod*", enabled=True))
    db.commit()
    assert can_act(db, run, lead)[0] is True      # test env not frozen


# ---- SLA -------------------------------------------------------------------
def test_sla_breach_is_flagged_once(db):
    settings_store.set(db, "sla.default_hours", 2)
    db.commit()
    make_policy(db, "std", [("Lead", R_LEAD, 1)], environment="demoTest", priority=10)
    run = intake(db, check_body(environment="demoTest"))
    assert run.sla_hours == 2
    assert check_sla_breaches(db) == 0            # not overdue yet

    run.requested_at = utcnow() - timedelta(hours=3)
    db.commit()
    assert check_sla_breaches(db) == 1
    db.refresh(run)
    assert run.sla_breached is True
    assert check_sla_breaches(db) == 0            # never twice


# ---- re-approval on change -------------------------------------------------
def test_changed_resubmission_reopens_the_run(db):
    make_policy(db, "two", [("Lead", R_LEAD, 1), ("Sec", R_SEC, 1)],
                environment="demoTest", priority=10)
    run = intake(db, check_body(key="rc:1", environment="demoTest",
                                payload={"services": [{"name": "a"}]}))
    lead = make_user(db, "lead", [R_LEAD])
    cast_vote(db, run, lead, True, "")            # clear stage 1
    db.refresh(run)
    assert run.stages[0].status == APPROVED

    # re-submit the SAME build with a different payload
    run2 = intake(db, check_body(key="rc:1", environment="demoTest",
                                 payload={"services": [{"name": "a"}, {"name": "b"}]}))
    db.refresh(run2)
    assert run2.reapproved_count == 1
    assert run2.stages[0].status == ACTIVE        # re-opened
    assert not any(s.decisions for s in run2.stages)   # prior votes cleared


def test_unchanged_resubmission_keeps_progress(db):
    make_policy(db, "two", [("Lead", R_LEAD, 1), ("Sec", R_SEC, 1)],
                environment="demoTest", priority=10)
    body = check_body(key="rc:2", environment="demoTest",
                      payload={"services": [{"name": "a"}]})
    run = intake(db, body)
    cast_vote(db, run, make_user(db, "lead", [R_LEAD]), True, "")
    intake(db, body)                              # identical re-submit
    db.refresh(run)
    assert run.reapproved_count == 0
    assert run.stages[0].status == APPROVED       # progress preserved


# ---- account self-service --------------------------------------------------
def test_change_own_password(client):
    login(client, "lead")
    assert client.post("/api/account/password",
                       json={"currentPassword": "wrong", "newPassword": "newpass12"}
                       ).status_code == 400
    ok = client.post("/api/account/password",
                     json={"currentPassword": "lead", "newPassword": "newpass12"})
    assert ok.status_code == 200
    # old password no longer works; the new one does
    assert client.post("/api/login", json={"username": "lead", "password": "lead"}).status_code == 401
    assert client.post("/api/login",
                       json={"username": "lead", "password": "newpass12"}).status_code == 200


def test_password_change_enforces_min_length(client):
    login(client, "admin")
    client.put("/api/settings", json={"key": "password.min_length", "value": 10})
    login(client, "lead")
    assert client.post("/api/account/password",
                       json={"currentPassword": "lead", "newPassword": "short"}
                       ).status_code == 400


def test_forgot_password_is_not_an_enumeration_oracle(client):
    # No SMTP in tests → always the same generic answer, whether or not the user exists.
    a = client.post("/api/auth/forgot", json={"identifier": "lead"})
    b = client.post("/api/auth/forgot", json={"identifier": "ghost-user"})
    assert a.status_code == b.status_code == 200
    assert a.json() == b.json()


def test_reset_token_sets_a_new_password(client, db):
    import hashlib
    user = db.execute(select(User).where(User.username == "lead")).scalar_one()
    uid = user.id
    token = "reset-token-xyz"
    db.add(PasswordReset(user_id=uid, token_hash=hashlib.sha256(token.encode()).hexdigest(),
                         expires_at=utcnow() + timedelta(minutes=10)))
    db.commit()
    r = client.post("/api/auth/reset", json={"token": token, "newPassword": "brandnew12"})
    assert r.status_code == 200
    assert client.post("/api/login",
                       json={"username": "lead", "password": "brandnew12"}).status_code == 200
    # the token can't be replayed
    assert client.post("/api/auth/reset",
                       json={"token": token, "newPassword": "again12345"}).status_code == 400


# ---- notification preferences ----------------------------------------------
def test_notification_preferences_round_trip(client):
    login(client, "lead")
    got = client.get("/api/account/notifications").json()
    assert "stage_open" in got["prefs"]["events"]
    client.put("/api/account/notifications",
               json={"email": True, "events": {"stage_open": False}})
    assert client.get("/api/account/notifications").json()["prefs"]["events"]["stage_open"] is False


# ---- four-eyes policy change ------------------------------------------------
def _make_second_policy_admin(client):
    """Create a second user holding policy-admin, so four-eyes has two people."""
    login(client, "admin")
    roles = client.get("/api/roles", params={"pageSize": 200}).json()["items"]
    pa = next(r for r in roles if r["key"] == "policy-admin")
    client.post("/api/users", json={
        "username": "polly", "displayName": "Polly", "email": "polly@x.com",
        "password": "Rev1ewGuard!", "roleIds": [pa["id"]], "groupIds": []})


def test_policy_change_needs_a_second_admin(client):
    login(client, "admin")
    client.put("/api/settings", json={"key": "policy.require_change_approval", "value": True})
    _make_second_policy_admin(client)

    login(client, "policyadmin")
    r = client.post("/api/policies", json={"name": "Guarded", "environmentPattern": "guard"})
    assert r.json().get("pending") is True
    cr_id = r.json()["changeRequest"]["id"]
    # the policy does not exist yet
    assert not any(p["key"] == "guarded" for p in
                   client.get("/api/policies").json()["items"])
    # the author cannot approve their own change
    assert client.post(f"/api/policy-changes/{cr_id}/approve", json={}).status_code == 403
    # a different policy admin can
    assert client.post("/api/login",
                       json={"username": "polly", "password": "Rev1ewGuard!"}).status_code == 200
    assert client.post(f"/api/policy-changes/{cr_id}/approve", json={}).status_code == 200
    assert any(p["key"] == "guarded" for p in client.get("/api/policies").json()["items"])


# ---- policy-as-code export/import ------------------------------------------
def test_policies_export_import_round_trip(client):
    login(client, "policyadmin")
    make = client.post("/api/policies", json={
        "name": "Exportable", "environmentPattern": "exp", "priority": 7})
    assert make.status_code == 201
    dump = client.get("/api/policies-export").json()
    assert dump["version"] == 1 and any(p["key"] == "exportable" for p in dump["policies"])

    # re-import with replace flips a field
    for p in dump["policies"]:
        if p["key"] == "exportable":
            p["priority"] = 42
    res = client.post("/api/policies-import", json={"policies": dump["policies"], "replace": True})
    assert res.json()["updated"] >= 1
    after = next(p for p in client.get("/api/policies").json()["items"] if p["key"] == "exportable")
    assert after["priority"] == 42
