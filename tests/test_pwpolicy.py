"""Password policy + runtime login/session security settings."""
from app import pwpolicy, settings_store


def login(client, username, password=None):
    r = client.post("/api/login", json={"username": username, "password": password or username})
    return r


# ---- password complexity (unit) --------------------------------------------
def test_password_complexity_rules(db):
    settings_store.set(db, "password.min_length", 10)
    settings_store.set(db, "password.require_uppercase", True)
    settings_store.set(db, "password.require_number", True)
    settings_store.set(db, "password.require_symbol", True)
    db.commit()

    assert pwpolicy.validate(db, "short1!A") is not None          # too short
    assert "uppercase" in pwpolicy.validate(db, "lowercase1!", "x")
    assert "number" in pwpolicy.validate(db, "NoNumbers!!", "x")
    assert "symbol" in pwpolicy.validate(db, "NoSymbols12", "x")
    assert pwpolicy.validate(db, "Str0ng&Pass!", "bob") is None   # satisfies all


def test_password_disallows_username_and_common(db):
    settings_store.set(db, "password.disallow_username", True)
    settings_store.set(db, "password.disallow_common", True)
    db.commit()
    assert "username" in pwpolicy.validate(db, "bobby-secret9", "bob")
    assert "common" in (pwpolicy.validate(db, "password", "x") or "")


# ---- enforced through the API ----------------------------------------------
def test_change_password_enforces_policy(client):
    login(client, "admin")
    client.put("/api/settings", json={"key": "password.require_number", "value": True})
    client.put("/api/settings", json={"key": "password.min_length", "value": 8})
    login(client, "lead")
    # no digit → rejected
    bad = client.post("/api/account/password",
                      json={"currentPassword": "lead", "newPassword": "NoDigitsHere"})
    assert bad.status_code == 400 and "number" in bad.json()["detail"]
    ok = client.post("/api/account/password",
                     json={"currentPassword": "lead", "newPassword": "Has1Digit2"})
    assert ok.status_code == 200


def test_admin_create_user_enforces_policy(client):
    login(client, "admin")
    client.put("/api/settings", json={"key": "password.require_symbol", "value": True})
    roles = client.get("/api/roles", params={"pageSize": 200}).json()["items"]
    rid = next(r["id"] for r in roles if r["key"] == "auditor")
    bad = client.post("/api/users", json={
        "username": "weakling", "displayName": "W", "email": "", "password": "NoSymbol123",
        "roleIds": [rid], "groupIds": []})
    assert bad.status_code == 400 and "symbol" in bad.json()["detail"]


# ---- login lockout tunable at runtime --------------------------------------
def test_login_lockout_uses_runtime_setting(client):
    from app import ratelimit
    ratelimit.reset()
    login(client, "admin")
    client.put("/api/settings", json={"key": "login.max_attempts", "value": 2})
    # two bad attempts trip the (runtime) threshold of 2
    assert client.post("/api/login", json={"username": "lead", "password": "x"}).status_code == 401
    assert client.post("/api/login", json={"username": "lead", "password": "x"}).status_code == 401
    locked = client.post("/api/login", json={"username": "lead", "password": "lead"})
    assert locked.status_code == 429
    ratelimit.reset()


def test_session_and_lockout_settings_exist(client):
    login(client, "admin")
    keys = {s["key"] for s in client.get("/api/settings").json()["items"]}
    assert {"login.max_attempts", "login.lockout_minutes",
            "session.idle_minutes", "session.absolute_hours",
            "password.require_uppercase", "password.disallow_common"} <= keys
