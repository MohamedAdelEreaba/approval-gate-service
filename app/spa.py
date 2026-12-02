"""Optionally serve the Angular app from FastAPI.

**In the normal deployment this does nothing.** The console is its own service
(see frontend/Dockerfile): nginx serves the bundle and reverse-proxies /api,
/auth and /logout here, so the backend image contains no static build at all and
this module only ever answers with the placeholder below.

It is kept for two cases that are genuinely useful:

  * ``uvicorn app.main:app`` in a plain checkout — you get a page explaining where
    the UI lives instead of a bare 404;
  * an all-in-one deployment, where a build is mounted or copied to ``app/spa``
    and this serves it, no gateway required.

When a build IS present, a catch-all returns ``index.html`` for any unreserved
path so the browser can deep-link into client-side routes and a hard refresh
still lands on the app. Hashed assets are returned as real files.
"""
import mimetypes
import os

from fastapi import HTTPException
from fastapi.responses import FileResponse, HTMLResponse

# Python's mimetypes table has no entry for webfonts on most systems, so
# FileResponse would fall back to text/plain. That is not cosmetic: the service
# sends `X-Content-Type-Options: nosniff`, and a browser will refuse to use a
# font served under the wrong type — the whole icon set would silently vanish.
mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("font/woff", ".woff")
mimetypes.add_type("font/ttf", ".ttf")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("application/manifest+json", ".webmanifest")

_HERE = os.path.dirname(__file__)
SPA_DIR = os.path.normpath(os.path.join(_HERE, "spa"))
_INDEX = os.path.join(SPA_DIR, "index.html")

# First path segment of everything the server owns; the SPA never renders these,
# so a stray request under them should 404 rather than yield the HTML shell.
_RESERVED = {"api", "auth", "healthz", "metrics", "docs", "redoc", "openapi.json"}


def _placeholder() -> HTMLResponse:
    return HTMLResponse(
        "<!doctype html><meta charset='utf-8'><title>Approval Gate</title>"
        "<div style='font:16px system-ui;max-width:40rem;margin:4rem auto;padding:0 1rem'>"
        "<h1>🛡️ Approval Gate</h1>"
        "<p>This is the <b>backend</b> service. The console is a separate service "
        "that serves the Angular app and proxies the API to this one.</p>"
        "<p>Run the whole stack with <code>docker compose up</code> and open the "
        "console on its port, or develop the UI with "
        "<code>cd frontend &amp;&amp; npm start</code>.</p>"
        "<p>The JSON API is here: <a href='/api/docs'>/api/docs</a>.</p></div>",
        status_code=200)


def mount_spa(app):
    has_build = os.path.isfile(_INDEX)

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        top = full_path.split("/", 1)[0]
        if top in _RESERVED:
            raise HTTPException(status_code=404)
        if not has_build:
            return _placeholder()
        # A real build asset (main.<hash>.js, styles.css, favicon, assets/…).
        if full_path:
            candidate = os.path.normpath(os.path.join(SPA_DIR, full_path))
            if (candidate == SPA_DIR or candidate.startswith(SPA_DIR + os.sep)) \
                    and os.path.isfile(candidate):
                return FileResponse(candidate)
        # Anything else is a client-side route — hand back the shell.
        return FileResponse(_INDEX)
