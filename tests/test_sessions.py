"""Session hardening: stable-identity binding + force-logout epochs.

A session must name WHO you are, not just a row id — so a database reseed that
reassigns ids (or a renamed/replaced account) can't silently make you someone
else. And an admin (or a global epoch bump) can end sessions immediately.
"""
from sqlalchemy import select

from app.config import settings
from app.models import User
from app.security import revoke_sessions


def login(client, username, password=None):
    r = client.post("/api/login", json={"username": username, "password": password or username})
    assert r.status_code == 200, r.text
    return client


def me(client):
    r = client.get("/api/me")
    return r.json() if r.status_code == 200 else None


def test_session_survives_and_identifies_the_right_user(client):
    login(client, "lead")
    assert me(client)["username"] == "lead"


def test_reassigned_row_id_does_not_become_a_different_user(client):
    """The exact `down -v` footgun: uid stays in the cookie, but if that row is
    now someone else, the session must be rejected — not silently swapped."""
    login(client, "lead")
    assert me(client)["username"] == "lead"

    from app.db import SessionLocal
    s = SessionLocal()
    try:
        lead = s.execute(select(User).where(User.username == "lead")).scalar_one()
        lead_id = lead.id
        # Simulate a reseed where this row id now belongs to a different person:
        # rename lead away and give a different account the same id-shaped slot.
        lead.username = "someone-else"
        lead.subject = None
        s.commit()
    finally:
        s.close()

    # Same cookie (uid=lead_id, ident="local:lead"), but row lead_id is no longer
    # "local:lead" → session rejected.
    assert me(client) is None
    assert lead_id                              # (sanity)


def test_deactivation_revokes_the_session_immediately(client):
    login(client, "lead")
    assert me(client) is not None

    from app.db import SessionLocal
    s = SessionLocal()
    try:
        lead = s.execute(select(User).where(User.username == "lead")).scalar_one()
        revoke_sessions(s, lead)               # what deactivation / logout-everywhere does
    finally:
        s.close()

    assert me(client) is None                  # old cookie no longer honored


def test_reactivation_does_not_resurrect_the_old_cookie(client):
    login(client, "sec1")
    from app.db import SessionLocal
    s = SessionLocal()
    try:
        u = s.execute(select(User).where(User.username == "sec1")).scalar_one()
        u.is_active = False
        revoke_sessions(s, u)                   # deactivate bumps the epoch
        u.is_active = True
        s.commit()
    finally:
        s.close()
    assert me(client) is None                   # epoch moved on → still logged out


def test_global_epoch_bump_logs_everyone_out(client, monkeypatch):
    login(client, "relmgr")
    assert me(client) is not None
    monkeypatch.setattr(settings, "SESSION_EPOCH", 1)   # "log everyone out" switch
    assert me(client) is None


def test_admin_can_sign_a_user_out_everywhere(client):
    login(client, "admin")                      # superadmin
    from app.db import SessionLocal
    s = SessionLocal()
    try:
        target = s.execute(select(User).where(User.username == "sec2")).scalar_one()
        tid, epoch_before = target.id, target.session_epoch or 0
    finally:
        s.close()
    r = client.post(f"/api/users/{tid}/logout-everywhere")
    assert r.status_code == 200, r.text
    s = SessionLocal()
    try:
        target = s.get(User, tid)
        assert (target.session_epoch or 0) == epoch_before + 1
    finally:
        s.close()


# ---- idle timeout ----------------------------------------------------------
# NOTE: the signed session cookie itself is only valid for SESSION_MAX_AGE (8h),
# and SessionMiddleware captured that at startup, so every jump below stays well
# inside it — otherwise a test would pass because the signature aged out rather
# than because the timeout worked.
def _who(client):
    body = me(client)
    return body["username"] if body else None


def _at(monkeypatch, base, seconds):
    from app import security
    monkeypatch.setattr(security.time, "time", lambda: base + seconds)


def test_session_expires_after_inactivity(client, monkeypatch):
    import time

    from app.config import settings
    monkeypatch.setattr(settings, "SESSION_IDLE_MINUTES", 30)
    monkeypatch.setattr(settings, "SESSION_ABSOLUTE_HOURS", 0)
    base = time.time()

    login(client, "lead")
    assert _who(client) == "lead"

    _at(monkeypatch, base, 31 * 60)          # 31 minutes with no requests
    assert _who(client) is None


def test_activity_keeps_the_session_alive(client, monkeypatch):
    import time

    from app.config import settings
    monkeypatch.setattr(settings, "SESSION_IDLE_MINUTES", 30)
    monkeypatch.setattr(settings, "SESSION_ABSOLUTE_HOURS", 0)
    base = time.time()

    login(client, "lead")
    _at(monkeypatch, base, 20 * 60)          # inside the window: slides it forward
    assert _who(client) == "lead"
    _at(monkeypatch, base, 40 * 60)          # 20 min after that interaction
    assert _who(client) == "lead"


def test_background_polling_does_not_keep_a_session_alive(client, monkeypatch):
    """The bug this fixes: the console polls /api/notifications every 15s, which
    refreshed the session forever, so an open tab never signed out."""
    import time

    from app.config import settings
    monkeypatch.setattr(settings, "SESSION_IDLE_MINUTES", 30)
    monkeypatch.setattr(settings, "SESSION_ABSOLUTE_HOURS", 0)
    base = time.time()

    login(client, "lead")
    for minutes in (10, 20, 29):             # poll like the UI does
        _at(monkeypatch, base, minutes * 60)
        assert client.get("/api/notifications?since=-1").status_code == 200

    _at(monkeypatch, base, 31 * 60)
    assert _who(client) is None               # polling did not count as activity


def test_absolute_cap_ends_even_a_continuously_active_session(client, monkeypatch):
    import time

    from app.config import settings
    monkeypatch.setattr(settings, "SESSION_IDLE_MINUTES", 30)
    monkeypatch.setattr(settings, "SESSION_ABSOLUTE_HOURS", 2)
    base = time.time()

    login(client, "lead")
    for minutes in range(10, 120, 10):        # busy the whole time
        _at(monkeypatch, base, minutes * 60)
        assert _who(client) == "lead"

    _at(monkeypatch, base, 2 * 3600 + 60)     # past the 2h ceiling
    assert _who(client) is None


def test_timeouts_can_be_disabled(client, monkeypatch):
    import time

    from app.config import settings
    monkeypatch.setattr(settings, "SESSION_IDLE_MINUTES", 0)
    monkeypatch.setattr(settings, "SESSION_ABSOLUTE_HOURS", 0)
    base = time.time()

    login(client, "lead")
    _at(monkeypatch, base, 6 * 3600)          # inside the cookie's own lifetime
    assert _who(client) == "lead"
