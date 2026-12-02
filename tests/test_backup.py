"""Bulk identity import/export and full-system backup & restore."""
from conftest import check_body

from sqlalchemy import select

from app.models import Group, Role, User


def login(client, username):
    r = client.post("/api/login", json={"username": username, "password": username})
    assert r.status_code == 200, r.text
    return client


# ---- per-entity bulk import/export -----------------------------------------
def test_roles_export_import_round_trip(client, db):
    login(client, "admin")                       # role.manage
    dump = client.get("/api/roles-export").json()
    assert dump["section"] == "roles" and any(r["key"] == "auditor" for r in dump["items"])

    # add a brand-new role by import
    new = {"key": "release-captains", "name": "Release Captains",
           "description": "", "permissions": ["run.approve", "queue.view"]}
    res = client.post("/api/roles-import", json={"items": [new], "replace": False})
    assert res.json()["created"] == 1
    role = db.execute(select(Role).where(Role.key == "release-captains")).scalar_one()
    assert set(role.permissions) == {"run.approve", "queue.view"}


def test_users_bulk_import_creates_accounts_with_roles(client, db):
    login(client, "admin")                       # user.manage
    payload = {"items": [
        {"username": "importedbob", "displayName": "Imported Bob",
         "email": "bob@example.com", "password": "bobpass12",
         "roles": ["demo-approvers-teamlead"], "groups": []},
    ], "replace": False}
    res = client.post("/api/users-import", json=payload)
    assert res.json()["created"] == 1
    # the new account can sign in and holds the imported role
    assert client.post("/api/login",
                       json={"username": "importedbob", "password": "bobpass12"}).status_code == 200
    u = db.execute(select(User).where(User.username == "importedbob")).scalar_one()
    assert "demo-approvers-teamlead" in [a.role.key for a in u.role_assignments]


def test_bulk_import_needs_the_entity_permission(client):
    login(client, "lead")                        # no user.manage
    assert client.post("/api/users-import",
                       json={"items": [], "replace": False}).status_code == 403
    assert client.get("/api/roles-export").status_code == 403


# ---- full-system backup & restore ------------------------------------------
def test_backup_export_selected_sections(client):
    login(client, "admin")                       # system.backup
    b = client.get("/api/backup/export", params={"include": "roles,users"}).json()
    assert b["version"] == 1
    assert set(b["sections"].keys()) == {"roles", "users"}
    assert "policies" not in b["sections"]


def test_backup_excludes_secrets_unless_asked(client):
    login(client, "admin")
    client.put("/api/settings", json={"key": "smtp.password", "value": "backupsecret"})
    # default export: the secret value must not be present anywhere
    plain = client.get("/api/backup/export", params={"include": "settings"}).text
    assert "backupsecret" not in plain
    # opt-in export includes it
    withsec = client.get("/api/backup/export",
                         params={"include": "settings", "secrets": "true"}).json()
    vals = {s["key"]: s.get("value") for s in withsec["sections"]["settings"]}
    assert vals.get("smtp.password") == "backupsecret"


def test_backup_restore_round_trip(client, db):
    login(client, "admin")
    # add a role, export a bundle, delete the role, then restore it
    client.post("/api/roles-import", json={"items": [
        {"key": "temp-role", "name": "Temp", "permissions": ["queue.view"]}], "replace": False})
    bundle = client.get("/api/backup/export", params={"include": "roles"}).json()
    role = db.execute(select(Role).where(Role.key == "temp-role")).scalar_one()
    db.delete(role)
    db.commit()
    assert db.execute(select(Role).where(Role.key == "temp-role")).scalar_one_or_none() is None

    res = client.post("/api/backup/import",
                      json={"bundle": bundle, "include": ["roles"], "replace": False})
    assert res.json()["restored"]["roles"]["created"] == 1
    assert db.execute(select(Role).where(Role.key == "temp-role")).scalar_one_or_none() is not None


def test_backup_needs_system_permission(client):
    login(client, "policyadmin")                 # policy.manage but not system.backup
    assert client.get("/api/backup/export").status_code == 403
    assert client.post("/api/backup/import",
                       json={"bundle": {}, "include": [], "replace": False}).status_code == 403
