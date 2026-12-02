"""Approval gate service — FastAPI app factory."""
import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from starlette.middleware.sessions import SessionMiddleware

from .config import settings
from .db import Base, SessionLocal, engine, get_db

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
log = logging.getLogger("approval")


_DEFAULT_SECRET = "dev-insecure-change-me"


def _check_secret_key():
    """A forgeable session cookie is a complete authentication bypass.

    The session cookie is signed with SECRET_KEY; anyone who knows it can mint a
    cookie for any uid. Booting a production posture (Keycloak auth) with the
    shipped default is therefore refused outright rather than merely warned about.
    """
    if settings.SECRET_KEY != _DEFAULT_SECRET:
        return
    if settings.keycloak_enabled:
        raise RuntimeError(
            "SECRET_KEY is the built-in default while AUTH_MODE=keycloak. "
            "Session cookies would be forgeable. Set SECRET_KEY to a random secret.")
    log.warning("SECRET_KEY is the built-in default — session cookies are forgeable. "
                "Fine for local dev only; set it for anything real.")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _check_secret_key()
    if settings.AUTO_CREATE_TABLES:
        Base.metadata.create_all(bind=engine)
    else:
        log.info("AUTO_CREATE_TABLES=false — manage the schema with "
                 "'alembic upgrade head'.")
    from .seed import seed
    db = SessionLocal()
    try:
        seed(db)
    finally:
        db.close()
    log.info("auth=%s queue=%s ado_mock=%s no_policy=%s kc_group_sync=%s",
             settings.AUTH_MODE, settings.QUEUE_MODE, settings.ADO_MOCK,
             settings.NO_POLICY_BEHAVIOR, settings.KEYCLOAK_GROUP_SYNC)
    if settings.AUTH_MODE not in ("local", "keycloak", "hybrid"):
        log.warning("AUTH_MODE=%r is not recognised — treating as local-only.",
                    settings.AUTH_MODE)
    if settings.local_enabled:
        log.warning("Local username/password accounts are active (AUTH_MODE=%s). "
                    "Keep their passwords strong; disable unused ones.", settings.AUTH_MODE)
    if not settings.INTAKE_TOKEN:
        log.warning("INTAKE_TOKEN is empty — POST /api/checks is unauthenticated.")

    from . import scheduler
    scheduler.start()
    try:
        yield
    finally:
        await scheduler.stop()


app = FastAPI(title="Approval Gate", version="2.0",
              docs_url="/api/docs", openapi_url="/api/openapi.json",
              lifespan=lifespan)

app.add_middleware(
    SessionMiddleware,
    secret_key=settings.SECRET_KEY,
    session_cookie="approval_session",
    same_site="lax",                       # blocks cross-site POSTs (CSRF)
    https_only=settings.SESSION_HTTPS_ONLY,
    max_age=settings.SESSION_MAX_AGE,
)

# Added last, so it wraps everything and stamps the final response.
from .headers import SecurityHeadersMiddleware  # noqa: E402

app.add_middleware(SecurityHeadersMiddleware)

from .api import router as api_router          # noqa: E402  (imported after settings/middleware)
from .api_account import router as account_router  # noqa: E402
from .api_admin import router as api_admin_router  # noqa: E402
from .api_backup import router as backup_router  # noqa: E402
from .api_settings import router as settings_router  # noqa: E402
from .i18n_api import router as i18n_router  # noqa: E402
from .integrations import router as integrations_router  # noqa: E402
from .spa import mount_spa  # noqa: E402
from .web import router as web_router  # noqa: E402

app.include_router(api_router)
app.include_router(account_router)
app.include_router(api_admin_router)
app.include_router(backup_router)
app.include_router(settings_router)
app.include_router(i18n_router)
app.include_router(integrations_router)
app.include_router(web_router)


@app.get("/healthz", include_in_schema=False)
def healthz():
    return {"status": "ok", "auth": settings.AUTH_MODE}


if settings.METRICS_ENABLED:
    from fastapi import Response  # noqa: E402
    from .metrics import render_metrics  # noqa: E402

    @app.get("/metrics", include_in_schema=False)
    def metrics(db=Depends(get_db)):
        return Response(render_metrics(db), media_type="text/plain; version=0.0.4")


# The Angular SPA owns the root and every non-reserved path. Registered LAST so
# its catch-all only sees requests no API/legacy/static route already claimed.
mount_spa(app)
