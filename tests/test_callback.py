"""Per-policy callback: custom webhook with templating, headers, auth & secrets."""
import base64
import json

from conftest import R_LEAD, check_body, make_policy, make_user

from app import gates
from app.config import settings
from app.crypto import encrypt
from app.service import cast_vote, intake


def _capture(monkeypatch):
    sent = {}
    monkeypatch.setattr(settings, "ADO_MOCK", False)
    monkeypatch.setattr(
        gates.httpx, "request",
        lambda method, url, **k: sent.update(
            method=method, url=url, headers=k.get("headers"),
            content=k.get("content"), json=k.get("json"))
        or type("R", (), {"status_code": 200, "text": ""})())
    return sent


def test_custom_webhook_templates_url_headers_and_payload(db, monkeypatch):
    sent = _capture(monkeypatch)
    p = make_policy(db, "cb", [("Lead", R_LEAD, 1)], environment="demoTest", priority=10)
    p.callback_mode = "webhook"
    p.callback_config = {
        "url": "https://ci.invalid/gate/$environment",
        "method": "POST",
        "headers": [{"key": "X-Env", "value": "$environment"}],
        "payload": '{"key":"$externalKey","result":"$result","approved":$approved}',
        "authType": "basic", "username": "svc", "password": encrypt("s3cret"),
    }
    db.commit()

    run = intake(db, check_body(key="cb:1", environment="demoTest"))
    assert run.callback_mode == "webhook"                    # snapshotted onto the run
    cast_vote(db, run, make_user(db, "lead", [R_LEAD]), True, "")   # finishes → delivers

    assert sent["url"] == "https://ci.invalid/gate/demoTest"   # $environment substituted
    assert sent["headers"]["X-Env"] == "demoTest"
    # basic auth: username + the DECRYPTED password
    assert sent["headers"]["Authorization"] == "Basic " + base64.b64encode(b"svc:s3cret").decode()
    body = json.loads(sent["content"].decode())
    assert body == {"key": "cb:1", "result": "approved", "approved": True}
    db.refresh(run)
    assert run.callback_state == "sent"


def test_custom_webhook_bearer_auth(db, monkeypatch):
    sent = _capture(monkeypatch)
    p = make_policy(db, "cb2", [("Lead", R_LEAD, 1)], environment="demoTest", priority=10)
    p.callback_mode = "webhook"
    p.callback_config = {"url": "https://ci.invalid/gate", "method": "POST",
                         "authType": "bearer", "token": encrypt("tok-123")}
    db.commit()
    run = intake(db, check_body(key="cb2:1", environment="demoTest"))
    cast_vote(db, run, make_user(db, "lead", [R_LEAD]), True, "")
    assert sent["headers"]["Authorization"] == "Bearer tok-123"


def test_azure_mode_still_reports_to_ado(db, monkeypatch):
    from app import ado
    monkeypatch.setattr(settings, "ADO_MOCK", False)
    sent = {}
    monkeypatch.setattr(ado.httpx, "post",
                        lambda url, json=None, headers=None, **k: sent.update(url=url)
                        or type("R", (), {"status_code": 200, "text": ""})())
    p = make_policy(db, "cb3", [("Lead", R_LEAD, 1)], environment="demoTest", priority=10)
    p.callback_mode = "azure_devops"
    db.commit()
    run = intake(db, check_body(key="cb3:1", environment="demoTest"))
    cast_vote(db, run, make_user(db, "lead", [R_LEAD]), True, "")
    assert "distributedtask" in sent["url"]                  # the ADO events endpoint


# ---- secret handling via the policy API ------------------------------------
def login(client, username):
    assert client.post("/api/login", json={"username": username, "password": username}).status_code == 200


def test_callback_secret_is_masked_and_kept_on_blank_resave(client):
    login(client, "policyadmin")
    made = client.post("/api/policies", json={
        "name": "Custom CB", "environmentPattern": "cbenv", "callbackMode": "webhook",
        "callbackConfig": {"url": "https://ci.example/gate", "authType": "basic",
                           "username": "svc", "password": "topsecret"}}).json()
    pid = made["id"]
    # the secret is never returned — only that one is set
    cfg = client.get(f"/api/policies/{pid}").json()["callbackConfig"]
    assert cfg["passwordSet"] is True and "password" not in cfg
    assert cfg["username"] == "svc" and cfg["url"] == "https://ci.example/gate"

    # re-saving with a blank password keeps the stored one
    client.put(f"/api/policies/{pid}", json={
        "name": "Custom CB", "environmentPattern": "cbenv", "callbackMode": "webhook",
        "callbackConfig": {"url": "https://ci.example/gate2", "authType": "basic",
                           "username": "svc", "password": ""}})
    cfg2 = client.get(f"/api/policies/{pid}").json()["callbackConfig"]
    assert cfg2["passwordSet"] is True and cfg2["url"] == "https://ci.example/gate2"
