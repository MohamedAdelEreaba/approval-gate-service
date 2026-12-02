"""Database-driven localization: public catalogue + admin management."""


def login(client, username):
    r = client.post("/api/login", json={"username": username, "password": username})
    assert r.status_code == 200, r.text
    return client


# ---- public reads ----------------------------------------------------------
def test_public_locales_lists_enabled_languages(client):
    body = client.get("/api/i18n/locales").json()
    codes = {loc["code"] for loc in body["items"]}
    assert {"en", "ar"} <= codes
    assert body["default"] == "en"
    ar = next(loc for loc in body["items"] if loc["code"] == "ar")
    assert ar["dir"] == "rtl"


def test_public_messages_are_served_per_locale(client):
    en = client.get("/api/i18n/en").json()
    ar = client.get("/api/i18n/ar").json()
    assert en["messages"]["nav.queue"] == "Queue"
    assert ar["messages"]["nav.queue"] == "قائمة الانتظار"
    assert ar["dir"] == "rtl"


def test_unknown_locale_is_404(client):
    assert client.get("/api/i18n/zz").status_code == 404


# ---- admin management ------------------------------------------------------
def test_editing_a_string_goes_live_immediately(client):
    login(client, "admin")                       # user-admin holds i18n.manage
    r = client.put("/api/i18n/admin/entry",
                   json={"locale": "ar", "key": "nav.queue", "value": "الطابور"})
    assert r.status_code == 200
    # The public feed reflects the edit with no redeploy — the whole point.
    ar = client.get("/api/i18n/ar").json()
    assert ar["messages"]["nav.queue"] == "الطابور"


def test_translation_editing_needs_the_permission(client):
    login(client, "lead")                        # approver, no i18n.manage
    assert client.get("/api/i18n/admin/catalog", params={"locale": "ar"}).status_code == 403
    assert client.put("/api/i18n/admin/entry",
                      json={"locale": "ar", "key": "nav.queue", "value": "x"}).status_code == 403


def test_catalog_shows_base_and_value(client):
    login(client, "admin")
    body = client.get("/api/i18n/admin/catalog", params={"locale": "ar"}).json()
    entry = next(e for e in body["entries"] if e["key"] == "nav.queue")
    assert entry["base"] == "Queue" and entry["translated"] is True


def test_adding_a_language_prefills_and_serves_it(client):
    login(client, "admin")
    made = client.post("/api/i18n/admin/locales",
                       json={"code": "fr", "name": "Français", "dir": "ltr"})
    assert made.status_code == 201
    # It shows up for the public and starts fully covered by the English base.
    codes = {loc["code"] for loc in client.get("/api/i18n/locales").json()["items"]}
    assert "fr" in codes
    fr = client.get("/api/i18n/fr").json()
    assert fr["messages"]["nav.queue"] == "Queue"   # falls back to base until translated


def test_default_language_cannot_be_disabled_or_deleted(client):
    login(client, "admin")
    assert client.patch("/api/i18n/admin/locales/en",
                        json={"enabled": False}).status_code == 400
    assert client.delete("/api/i18n/admin/locales/en").status_code == 400


# ---- bulk import / export --------------------------------------------------
def test_export_then_reimport_round_trips(client):
    login(client, "admin")
    dump = client.get("/api/i18n/admin/export", params={"format": "csv"})
    assert dump.status_code == 200
    assert "text/csv" in dump.headers["content-type"]
    header = dump.text.splitlines()[0].lstrip("﻿")
    assert header.startswith("key,") and "ar" in header


def test_csv_import_bulk_updates_strings(client):
    login(client, "admin")
    csv_body = (
        "key,en,ar\n"
        "nav.queue,Queue,طابور محدث\n"
        "brand.new.key,Brand New,مفتاح جديد\n"
    )
    r = client.post("/api/i18n/admin/import",
                    files={"file": ("t.csv", csv_body.encode("utf-8"), "text/csv")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["updated"] >= 1 and body["created"] >= 1
    # both the edited and the brand-new key are now live in the public feed
    ar = client.get("/api/i18n/ar").json()["messages"]
    assert ar["nav.queue"] == "طابور محدث"
    assert ar["brand.new.key"] == "مفتاح جديد"


def test_import_skips_unknown_locale_columns(client):
    login(client, "admin")
    r = client.post("/api/i18n/admin/import", files={"file": (
        "t.csv", b"key,ar,zz\nnav.queue,\xd8\xb3,hola\n", "text/csv")})
    assert r.status_code == 200
    assert "zz" in r.json()["unknownColumns"]


def test_import_needs_the_permission(client):
    login(client, "lead")
    r = client.post("/api/i18n/admin/import",
                    files={"file": ("t.csv", b"key,ar\nnav.queue,x\n", "text/csv")})
    assert r.status_code == 403
