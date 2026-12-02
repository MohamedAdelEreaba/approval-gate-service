"""Security regression tests for the fixes from the security review."""
import pytest
from conftest import check_body

from app.util import safe_url


# ---- dangerous-URL neutralization (stored XSS via the intake payload) -------
@pytest.mark.parametrize("bad", [
    "javascript:alert(document.cookie)",
    "JavaScript:alert(1)",
    "  javascript:alert(1)",
    "data:text/html,<script>alert(1)</script>",
    "vbscript:msgbox(1)",
    "file:///etc/passwd",
    "//evil.example.com/phish",
])
def test_dangerous_urls_render_inert(bad):
    assert safe_url(bad) == ""


@pytest.mark.parametrize("good", [
    "https://azuredevops.example/_git/app/pullrequest/1",
    "http://internal/build/2",
    "mailto:release@example.com",
    "/runs/5",
])
def test_safe_urls_pass_through(good):
    assert safe_url(good) == good


def test_run_detail_neutralizes_a_javascript_url(client):
    """A javascript: URL in the release payload must not reach an href verbatim."""
    body = check_body()
    body["runUrl"] = "javascript:fetch('/api/runs/1/approve',{method:'POST'})"
    body["payload"] = {
        "services": [], "workItems": [
            {"id": "1", "title": "x", "type": "Bug", "state": "Done",
             "url": "javascript:alert(1)"}],
        "pr": {"id": "1", "title": "p", "url": "javascript:alert(2)"},
        "commits": [],
    }
    run_id = client.post("/api/checks", json=body,
                         headers={"X-Gate-Token": "test-token"}).json()["id"]

    client.post("/api/login", json={"username": "lead", "password": "lead"})
    run = client.get(f"/api/runs/{run_id}").json()
    # Neutralized at the API boundary, so no client can put it in an href.
    assert run["runUrl"] == ""


# ---- login timing does not leak whether a username exists -------------------
def test_local_login_verifies_a_hash_even_for_unknown_users(client):
    """Both a wrong password and a missing user must fail the same way."""
    missing = client.post("/api/login", json={"username": "no-such-person", "password": "x"})
    wrong = client.post("/api/login", json={"username": "lead", "password": "wrong"})
    # Identical status AND body — nothing distinguishes "no such user" from
    # "wrong password", so the endpoint is not a username oracle.
    assert missing.status_code == wrong.status_code == 401
    assert missing.json() == wrong.json()


# ---- SECRET_KEY guard -------------------------------------------------------
def test_default_secret_key_is_refused_in_keycloak_mode(monkeypatch):
    from app import main
    from app.config import settings

    monkeypatch.setattr(settings, "SECRET_KEY", "dev-insecure-change-me")
    monkeypatch.setattr(settings, "AUTH_MODE", "keycloak")
    with pytest.raises(RuntimeError, match="forgeable"):
        main._check_secret_key()


def test_default_secret_key_only_warns_in_local_mode(monkeypatch):
    from app import main
    from app.config import settings

    monkeypatch.setattr(settings, "SECRET_KEY", "dev-insecure-change-me")
    monkeypatch.setattr(settings, "AUTH_MODE", "local")
    main._check_secret_key()          # must not raise


# ---- SSRF guard on the outbound callback -----------------------------------
def test_callback_scheme_must_be_http(monkeypatch):
    from app import ado
    from app.config import settings
    monkeypatch.setattr(settings, "ADO_ALLOWED_CALLBACK_HOSTS", [])
    for bad in ["file:///etc/passwd", "ftp://host/x", "gopher://host", ""]:
        ok, _ = ado.validate_callback_url(bad)
        assert not ok
    assert ado.validate_callback_url("https://ado.example/x")[0]
    assert ado.validate_callback_url("http://ado.example/x")[0]


def test_callback_host_allowlist_is_enforced_when_set(monkeypatch):
    from app import ado
    from app.config import settings
    monkeypatch.setattr(settings, "ADO_ALLOWED_CALLBACK_HOSTS", ["ado.example"])
    assert ado.validate_callback_url("https://ado.example/plan")[0]
    ok, reason = ado.validate_callback_url("https://evil.example/plan")
    assert not ok and "not in ADO_ALLOWED_CALLBACK_HOSTS" in reason


def test_disallowed_callback_host_blocks_delivery(client, monkeypatch):
    """A run whose callback host is off the allowlist is decided but not delivered."""
    from app import ado
    from app.config import settings
    monkeypatch.setattr(settings, "ADO_MOCK", False)
    monkeypatch.setattr(settings, "ADO_ALLOWED_CALLBACK_HOSTS", ["ado.example"])
    called = []
    monkeypatch.setattr(ado.httpx, "post", lambda *a, **k: called.append(1))

    run_id = client.post("/api/checks", json=check_body(callback={
        "planUrl": "http://169.254.169.254/latest/meta-data", "projectId": "P",
        "hubName": "build", "planId": "plan-1", "jobId": "j", "taskInstanceId": "t"}),
        headers={"X-Gate-Token": "test-token"}).json()["id"]

    for who in ("lead", "sec1", "sec2", "relmgr"):
        client.post("/api/login", json={"username": who, "password": who})
        client.post(f"/api/runs/{run_id}/approve", json={})

    client.post("/api/login", json={"username": "queueadmin", "password": "queueadmin"})              # admin sees all runs
    detail = client.get(f"/api/runs/{run_id}").json()
    assert detail["status"] == "approved"            # decision stands
    assert detail["callbackState"] == "failed"       # but nothing was sent
    assert not called                                # httpx.post never invoked


# ---- payload size cap ------------------------------------------------------
def test_oversized_payload_is_rejected(client, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "MAX_PAYLOAD_BYTES", 2048)
    body = check_body()
    body["payload"] = {"blob": "A" * 5000}
    resp = client.post("/api/checks", json=body, headers={"X-Gate-Token": "test-token"})
    assert resp.status_code == 413


def test_normal_payload_is_accepted(client):
    body = check_body()
    body["payload"] = {"services": [{"name": "auth-api"}]}
    resp = client.post("/api/checks", json=body, headers={"X-Gate-Token": "test-token"})
    assert resp.status_code == 200
