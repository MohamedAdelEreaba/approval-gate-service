"""The JSON API the Angular SPA drives: auth, and the admin CRUD surfaces.

Seeded demo accounts (password == username):
  admin       user administrator (users/groups/roles only)
  policyadmin policy administrator (policies only)
  queueadmin  approver administrator (queue operations)
  auditor     read-only global observer
  viewer      plain viewer
"""
from conftest import check_body


def login(client, username):
    resp = client.post("/api/login", json={"username": username, "password": username})
    assert resp.status_code == 200, resp.text
    return resp.json()


def push(client, **kw):
    return client.post("/api/checks", json=check_body(**kw),
                       headers={"X-Gate-Token": "test-token"})


# ---- auth ------------------------------------------------------------------
def test_auth_config_advertises_local(client):
    cfg = client.get("/api/auth/config").json()
    assert cfg["localEnabled"] is True
    assert cfg["keycloakEnabled"] is False
    assert cfg["authMode"] == "local"
    assert cfg["keycloakLoginUrl"] is None


def test_json_login_sets_a_session_and_returns_identity(client):
    me = login(client, "policyadmin")
    assert me["username"] == "policyadmin"
    assert me["roles"] == ["policy-admin"]
    assert me["permissions"] == ["policy.manage"]    # policy management, nothing else
    # the cookie now authorizes /api/me
    assert client.get("/api/me").json()["username"] == "policyadmin"


def test_bad_password_is_401(client):
    resp = client.post("/api/login", json={"username": "admin", "password": "nope"})
    assert resp.status_code == 401


def test_logout_clears_the_session(client):
    login(client, "viewer")
    assert client.post("/api/logout").json() == {"ok": True}
    assert client.get("/api/me").status_code == 401


# ---- policies --------------------------------------------------------------
def test_only_policy_manage_can_list_policies(client):
    login(client, "viewer")
    assert client.get("/api/policies").status_code == 403
    login(client, "auditor")
    assert client.get("/api/policies").status_code == 403
    login(client, "admin")                     # user administrator - identity only
    assert client.get("/api/policies").status_code == 403
    login(client, "policyadmin")
    body = client.get("/api/policies").json()
    assert any(p["key"] == "demo-test-standard" for p in body["items"])


def test_policy_create_update_stage_lifecycle(client):
    login(client, "policyadmin")
    created = client.post("/api/policies", json={
        "name": "Payments gate", "pipelinePattern": "pay-*",
        "environmentPattern": "prod", "priority": 5}).json()
    pid = created["id"]
    assert created["key"] == "payments-gate"
    assert created["stages"] == []

    # add two stages
    client.post(f"/api/policies/{pid}/stages",
                json={"name": "Lead", "approverRole": "leads", "minApprovals": 1})
    p = client.post(f"/api/policies/{pid}/stages",
                    json={"name": "Sec", "approverRole": "security", "minApprovals": 2}).json()
    assert [s["name"] for s in p["stages"]] == ["Lead", "Sec"]
    assert p["stages"][1]["minApprovals"] == 2

    # move the second stage up
    sid2 = p["stages"][1]["id"]
    p = client.post(f"/api/policies/{pid}/stages/{sid2}/move", json={"direction": "up"}).json()
    assert [s["name"] for s in p["stages"]] == ["Sec", "Lead"]

    # delete a stage, renumbering keeps order 1..N
    p = client.request("DELETE", f"/api/policies/{pid}/stages/{sid2}").json()
    assert [s["order"] for s in p["stages"]] == [1]

    # update the policy body
    p = client.put(f"/api/policies/{pid}", json={
        "name": "Payments gate v2", "enabled": False}).json()
    assert p["name"] == "Payments gate v2" and p["enabled"] is False

    # delete it
    assert client.delete(f"/api/policies/{pid}").json() == {"ok": True}
    assert client.get(f"/api/policies/{pid}").status_code == 404


def test_policy_create_rejects_duplicate_key(client):
    login(client, "policyadmin")
    r = client.post("/api/policies", json={"name": "demo test standard"})
    assert r.status_code == 409           # slugifies to an existing seeded key


def test_dry_run_resolves_the_matching_policy(client):
    login(client, "policyadmin")
    r = client.get("/api/policies/dry-run",
                   params={"pipeline": "app-a", "environment": "demoTest",
                           "branch": "test"}).json()
    assert r["matched"]["key"] == "demo-test-standard"
    assert [s["name"] for s in r["stages"]] == \
        ["Team lead sign-off", "Security review", "Release manager"]


# ---- roles -----------------------------------------------------------------
def test_role_management_needs_role_manage(client):
    login(client, "policyadmin")
    assert client.post("/api/roles", json={"name": "x"}).status_code == 403
    login(client, "admin")
    r = client.post("/api/roles", json={
        "key": "payments-approvers", "name": "Payments Approvers",
        "permissions": ["queue.view", "run.approve", "not.a.real.permission"]}).json()
    assert r["key"] == "payments-approvers"
    # Unknown permissions are dropped rather than stored.
    assert r["permissions"] == ["queue.view", "run.approve"]
    assert client.delete(f"/api/roles/{r['id']}").json() == {"ok": True}


def test_built_in_roles_cannot_be_deleted(client):
    login(client, "admin")
    roles = {r["key"]: r for r in client.get("/api/roles").json()["items"]}
    assert roles["user-admin"]["isSystem"] is True
    assert client.delete(f"/api/roles/{roles['user-admin']['id']}").status_code == 409


def test_a_role_named_by_a_stage_cannot_be_deleted(client):
    login(client, "admin")
    roles = {r["key"]: r for r in client.get("/api/roles").json()["items"]}
    lead = roles["demo-approvers-teamlead"]
    assert lead["onStages"] is True
    assert client.delete(f"/api/roles/{lead['id']}").status_code == 409


def test_cannot_strip_the_last_user_manage_permission(client):
    """The lockout guard: no edit may leave the install with no administrator."""
    login(client, "admin")
    roles = {r["key"]: r for r in client.get("/api/roles").json()["items"]}
    admin_role = roles["user-admin"]
    r = client.put(f"/api/roles/{admin_role['id']}",
                   json={"name": admin_role["name"], "permissions": ["queue.view"]})
    assert r.status_code == 409


def test_policy_admin_may_read_roles_to_pick_an_approver(client):
    """Choosing a stage's approver role needs the catalogue, not the power to edit it."""
    login(client, "policyadmin")
    assert client.get("/api/roles").status_code == 200
    assert client.post("/api/roles", json={"name": "nope"}).status_code == 403


def test_permission_catalogue_is_readable(client):
    from app import permissions as perms
    login(client, "viewer")
    items = client.get("/api/permissions").json()["items"]
    assert {i["key"] for i in items} == set(perms.ALL)


# ---- groups ----------------------------------------------------------------
def test_groups_grant_nothing_until_a_role_is_attached(client):
    login(client, "admin")
    roles = {r["key"]: r["id"] for r in client.get("/api/roles").json()["items"]}
    g = client.post("/api/groups", json={"key": "payments-team",
                                         "name": "Payments Team"}).json()
    assert g["key"] == "payments-team" and g["roles"] == []

    g = client.put(f"/api/groups/{g['id']}",
                   json={"name": "Payments Team",
                         "roleIds": [roles["demo-approvers-security"]]}).json()
    assert [r["key"] for r in g["roles"]] == ["demo-approvers-security"]
    assert client.delete(f"/api/groups/{g['id']}").json() == {"ok": True}


def test_group_membership_confers_the_group_roles(client):
    login(client, "admin")
    roles = {r["key"]: r["id"] for r in client.get("/api/roles").json()["items"]}
    g = client.post("/api/groups", json={
        "key": "sec-team", "name": "Security Team",
        "roleIds": [roles["demo-approvers-security"]]}).json()
    u = client.post("/api/users", json={
        "username": "grouper", "displayName": "G", "password": "TeamAccess12",
        "groupIds": [g["id"]]}).json()
    assert "demo-approvers-security" in u["roles"]      # inherited, not direct
    assert u["directRoles"] == []


# ---- audit -----------------------------------------------------------------
def test_audit_is_visible_to_auditor_admin_superadmin_not_viewer(client):
    login(client, "policyadmin")
    client.post("/api/policies", json={"name": "Audited Policy"})   # writes an audit row
    for who in ("queueadmin", "auditor"):
        login(client, who)
        assert client.get("/api/audit").status_code == 200
    login(client, "viewer")
    assert client.get("/api/audit").status_code == 403
    login(client, "auditor")
    events = client.get("/api/audit", params={"action": "policy.created"}).json()
    assert events["total"] >= 1
    assert all(e["action"] == "policy.created" for e in events["items"])


# ---- delegations -----------------------------------------------------------
def test_delegation_create_and_revoke(client):
    login(client, "sec1")
    cand = client.get("/api/delegations").json()
    sec2 = next(u["id"] for u in cand["candidates"] if u["username"] == "sec2")
    created = client.post("/api/delegations",
                          json={"delegateId": sec2, "note": "OOO"}).json()
    assert created["delegate"] == "sec2" and created["active"] is True

    mine = client.get("/api/delegations").json()["mine"]
    assert len(mine) == 1
    assert client.delete(f"/api/delegations/{created['id']}").json() == {"ok": True}
    assert client.get("/api/delegations").json()["mine"] == []


# ---- metrics ---------------------------------------------------------------
def test_metrics_summary_counts_the_queue(client):
    push(client)
    push(client, key="plan-2:job-2:task-2")
    login(client, "queueadmin")
    m = client.get("/api/metrics/summary").json()
    assert m["byStatus"]["pending"] == 2
    assert m["activeStages"] >= 2
    login(client, "viewer")
    assert client.get("/api/metrics/summary").status_code == 403


# ---- board pagination ------------------------------------------------------
def test_every_board_paginates_and_filters(client):
    """Roles, groups and policies return the same envelope the queue and users
    boards already did, so one paginator component drives them all."""
    login(client, "admin")
    for url in ("/api/roles", "/api/groups"):
        body = client.get(url, params={"pageSize": 2}).json()
        assert set(body) >= {"items", "page", "pages", "pageSize", "total"}, url
        assert len(body["items"]) <= 2, url
        assert body["pageSize"] == 2

    roles = client.get("/api/roles", params={"pageSize": 2}).json()
    assert roles["total"] >= 4 and roles["pages"] >= 2

    # page 2 is a different slice
    page1 = [r["key"] for r in client.get("/api/roles", params={"pageSize": 2, "page": 1}).json()["items"]]
    page2 = [r["key"] for r in client.get("/api/roles", params={"pageSize": 2, "page": 2}).json()["items"]]
    assert page1 and page2 and not set(page1) & set(page2)

    # the text filter narrows it
    filtered = client.get("/api/roles", params={"q": "policy"}).json()
    assert filtered["items"] and all("policy" in r["key"] or "policy" in r["name"].lower()
                                     or any("policy" in p for p in r["permissions"])
                                     for r in filtered["items"])


def test_policies_board_paginates_and_keeps_environments(client):
    login(client, "policyadmin")
    body = client.get("/api/policies", params={"pageSize": 1}).json()
    assert len(body["items"]) == 1
    assert body["total"] >= 3 and body["pages"] >= 3
    # the environment list the editor needs must survive pagination
    assert body["environments"]

    hit = client.get("/api/policies", params={"q": "demo"}).json()
    assert hit["items"] and all("demo" in p["key"] for p in hit["items"])


def test_pickers_can_still_fetch_the_whole_catalogue(client):
    """Stage/role pickers ask for a large page rather than a separate endpoint."""
    login(client, "admin")
    everything = client.get("/api/roles", params={"pageSize": 200}).json()
    assert len(everything["items"]) == everything["total"]
    assert everything["pages"] == 1
