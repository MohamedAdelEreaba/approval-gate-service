"""HTTP surface: intake auth, session-gated reads, and the simulated ADO loop.

These run against the app's own seeded policies (`demo-test-standard`: team lead →
2× security → release manager) and seeded local accounts, whose passwords equal
their usernames.
"""
from conftest import check_body



def login(client, username):
    resp = client.post("/api/login", json={"username": username, "password": username})
    assert resp.status_code == 200, resp.text
    return client


def push(client, **kw):
    body = check_body(**kw)
    return client.post("/api/checks", json=body, headers={"X-Gate-Token": "test-token"})


# ---- intake authentication -------------------------------------------------
def test_intake_requires_the_shared_secret(client):
    resp = client.post("/api/checks", json=check_body())
    assert resp.status_code == 401

    resp = client.post("/api/checks", json=check_body(),
                       headers={"X-Gate-Token": "wrong"})
    assert resp.status_code == 401


def test_intake_returns_the_stages_it_assigned(client):
    resp = push(client)
    assert resp.status_code == 200
    data = resp.json()
    assert data["policy"].startswith("Demo App")
    assert [s["name"] for s in data["stages"]] == \
        ["Team lead sign-off", "Security review", "Release manager"]
    assert data["stages"][1]["minApprovals"] == 2


def test_empty_external_key_is_rejected_not_a_500(client):
    resp = client.post("/api/checks", json=check_body(key=""),
                       headers={"X-Gate-Token": "test-token"})
    assert resp.status_code == 422


# ---- reads are not anonymous ----------------------------------------------
def test_listing_requires_a_session(client):
    push(client)
    assert client.get("/api/runs").status_code == 401


def test_listing_works_once_signed_in(client):
    push(client)
    login(client, "lead")
    body = client.get("/api/runs").json()
    assert body["total"] == 1 and body["page"] == 1 and body["pages"] == 1
    assert len(body["items"]) == 1
    assert body["items"][0]["currentStage"] == "Team lead sign-off"
    assert body["items"][0]["stagesTotal"] == 3


# ---- decisions over HTTP ---------------------------------------------------
def test_full_approval_walk_through_the_api(client):
    run_id = push(client).json()["id"]

    login(client, "lead")
    assert client.post(f"/api/runs/{run_id}/approve", json={"note": "ok"}).status_code == 200

    login(client, "sec1")
    body = client.post(f"/api/runs/{run_id}/approve", json={}).json()
    assert body["status"] == "pending"          # quorum of 2 not met yet

    login(client, "sec2")
    client.post(f"/api/runs/{run_id}/approve", json={})

    login(client, "relmgr")
    body = client.post(f"/api/runs/{run_id}/approve", json={}).json()
    assert body["status"] == "approved"


def test_wrong_group_gets_409_with_a_reason(client):
    run_id = push(client).json()["id"]
    login(client, "relmgr")                      # release manager at the team-lead stage
    resp = client.post(f"/api/runs/{run_id}/approve", json={})
    assert resp.status_code == 409
    assert "demo-approvers-teamlead" in resp.json()["detail"]


def test_viewer_cannot_even_see_the_run(client):
    """A viewer is in no stage's group, so the run is outside their lane: 404
    (policy-scoped visibility — not a 409, which would reveal it exists)."""
    run_id = push(client).json()["id"]
    login(client, "viewer")
    assert client.post(f"/api/runs/{run_id}/approve", json={}).status_code == 404
    assert client.get(f"/api/runs/{run_id}").status_code == 404


def test_cancel_route_is_not_swallowed_by_the_action_route(client):
    """/runs/{id}/cancel must reach the admin handler, not decide(action='cancel')."""
    run_id = push(client).json()["id"]
    login(client, "lead")
    assert client.post(f"/api/runs/{run_id}/cancel", json={}).status_code == 403

    login(client, "policyadmin")     # policy admin does NOT own the queue
    assert client.post(f"/api/runs/{run_id}/cancel", json={}).status_code == 403

    login(client, "queueadmin")      # the approver admin owns run operations
    assert client.post(f"/api/runs/{run_id}/cancel", json={}).status_code == 200


def test_unknown_action_is_a_400(client):
    run_id = push(client).json()["id"]
    login(client, "lead")
    assert client.post(f"/api/runs/{run_id}/sideways", json={}).status_code == 400


def test_eligibility_explains_the_block(client):
    run_id = push(client).json()["id"]
    login(client, "sec1")
    body = client.get(f"/api/runs/{run_id}/eligibility").json()
    assert body["allowed"] is False
    assert body["stage"] == "Team lead sign-off"


class _Resp:
    status_code = 200
    text = ""


# ---- the outbound Azure DevOps callback -----------------------------------
def test_completed_run_posts_a_taskcompleted_callback(client, monkeypatch):
    """With ADO_MOCK off, `send_decision` builds a genuine request. We capture the
    outbound call and assert its URL, bearer header and body — the delivery path
    is exercised, not stubbed away."""
    from app import ado
    from app.config import settings

    monkeypatch.setattr(settings, "ADO_MOCK", False)
    sent = []

    def capture(url, json=None, headers=None, **kwargs):
        sent.append({"url": url, "json": json, "headers": headers})
        return _Resp()

    monkeypatch.setattr(ado.httpx, "post", capture)

    run_id = push(client, callback={
        "planUrl": "https://ado.example/DefaultCollection", "projectId": "PROJ",
        "hubName": "build", "planId": "plan-1", "jobId": "job-1",
        "taskInstanceId": "task-1", "authToken": "cb-secret",
    }).json()["id"]

    for who in ("lead", "sec1", "sec2", "relmgr"):
        login(client, who)
        client.post(f"/api/runs/{run_id}/approve", json={})

    assert len(sent) == 1
    call = sent[0]
    assert call["url"].endswith("/plans/plan-1/events?api-version=2.0-preview.1")
    assert call["url"].startswith("https://ado.example/DefaultCollection/PROJ")
    assert call["json"] == {"name": "TaskCompleted", "taskId": "task-1",
                            "jobId": "job-1", "result": "succeeded"}
    assert call["headers"]["Authorization"] == "Bearer cb-secret"

    assert client.get(f"/api/runs/{run_id}").json()["callbackState"] == "sent"


def test_failed_delivery_keeps_the_decision_and_can_be_retried(client, db, monkeypatch):
    from app import ado
    from app.config import settings

    monkeypatch.setattr(settings, "ADO_MOCK", False)
    monkeypatch.setattr(ado.httpx, "post", _boom)

    run_id = push(client).json()["id"]
    for who in ("lead", "sec1", "sec2", "relmgr"):
        login(client, who)
        client.post(f"/api/runs/{run_id}/approve", json={})

    login(client, "queueadmin")      # approver admin sees all runs + owns retry
    detail = client.get(f"/api/runs/{run_id}").json()
    assert detail["status"] == "approved"          # the human decision stands
    assert detail["callbackState"] == "failed"

    # Delivery is retryable, and succeeds once the far end is reachable again.
    monkeypatch.setattr(settings, "ADO_MOCK", True)
    retry = client.post(f"/api/runs/{run_id}/callback/retry").json()
    assert retry["ok"] is True
    assert retry["callbackState"] == "mocked"


def _boom(*_args, **_kwargs):
    import httpx
    raise httpx.ConnectError("simulated network failure")


# ---- read surface ----------------------------------------------------------
def test_the_queue_surface_answers_for_someone_who_can_see_runs(client):
    run_id = push(client).json()["id"]
    login(client, "queueadmin")      # holds run.view_all
    assert client.get("/api/runs").status_code == 200
    assert client.get(f"/api/runs/{run_id}").status_code == 200


def test_a_policy_admin_cannot_see_the_queue_at_all(client):
    """Authoring policies grants no visibility of the builds they gate."""
    run_id = push(client).json()["id"]
    login(client, "policyadmin")
    # Scoped to nothing: the listing is empty and the run is a 404, not a 403,
    # so its existence is not disclosed.
    assert client.get("/api/runs").json()["total"] == 0
    assert client.get(f"/api/runs/{run_id}").status_code == 404


