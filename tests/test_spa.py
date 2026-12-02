"""The SPA shell owns the root; server paths stay reserved; Jinja lives at /legacy."""


def test_root_serves_the_spa_shell(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]


def test_client_side_routes_fall_through_to_the_shell(client):
    # A deep link the Angular router owns must still return 200 HTML on a refresh.
    for path in ("/queue", "/policies", "/runs/7", "/login"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert "text/html" in r.headers["content-type"]


def test_reserved_prefixes_never_yield_the_shell(client):
    # An unknown API path is a 404, not the HTML shell.
    assert client.get("/api/does-not-exist").status_code == 404
    # A real API route still answers (401 without a session, not the shell).
    assert client.get("/api/runs").status_code == 401


def test_the_retired_legacy_console_is_gone(client):
    """/legacy was removed once the SPA reached parity. Those paths are no longer
    reserved, so they fall through to the SPA like any other client-side route."""
    for path in ("/legacy", "/legacy/login", "/admin", "/admin/users", "/r/1"):
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 200, path
        assert "text/html" in r.headers["content-type"], path
        # Definitively not a Jinja page any more.
        assert "<form" not in r.text.lower(), path


# ---- security headers ------------------------------------------------------
def test_security_headers_are_set(client):
    r = client.get("/")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["x-frame-options"] == "DENY"
    csp = r.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in csp
    assert "object-src 'none'" in csp
    # The SPA is fully self-hosted, so scripts never need an external origin.
    assert "script-src 'self'" in csp


def test_api_docs_keep_a_relaxed_policy(client):
    """Swagger UI loads a CDN bundle and an inline initializer — a strict CSP
    would simply break the page, so the docs paths are exempt."""
    r = client.get("/api/docs")
    assert r.status_code == 200
    assert "content-security-policy" not in r.headers
    assert "x-frame-options" not in r.headers
    # The cheap, always-safe header still applies everywhere.
    assert r.headers["x-content-type-options"] == "nosniff"


def test_hsts_only_when_https_is_configured(client, monkeypatch):
    assert "strict-transport-security" not in client.get("/").headers

    from app.config import settings
    monkeypatch.setattr(settings, "SESSION_HTTPS_ONLY", True)
    assert "strict-transport-security" in client.get("/").headers


def test_webfonts_get_a_real_mime_type():
    """`nosniff` makes a wrong content type fatal: a font served as text/plain
    is rejected outright, which would silently empty the whole icon set."""
    import mimetypes

    import app.spa  # noqa: F401  (registering the types is an import side effect)

    assert mimetypes.guess_type("x.woff2")[0] == "font/woff2"
    assert mimetypes.guess_type("x.woff")[0] == "font/woff"
