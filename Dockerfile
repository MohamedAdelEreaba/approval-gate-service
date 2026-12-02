# The backend service: FastAPI only.
#
# The console is a separate service that builds and serves the Angular app and
# reverse-proxies these paths to it — see frontend/Dockerfile. There is no Node
# in this image and no static bundle: this container speaks JSON and the two
# redirect endpoints the Keycloak flow needs.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /srv

# Deps first (better layer caching).
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
# Alembic migrations (run `alembic upgrade head` for production schema management).
COPY migrations ./migrations
COPY alembic.ini ./alembic.ini

# Don't run as root.
RUN useradd --create-home --uid 10001 gate && chown -R gate:gate /srv
USER gate

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz',timeout=2).status==200 else 1)"

# 1 worker is right for an approval console: the FIFO/quorum logic assumes a
# single process reading its own writes. Scale with replicas + Postgres if needed.
#
# --proxy-headers/--forwarded-allow-ips: the frontend service terminates the
# public connection, so the scheme and client IP arrive as X-Forwarded-*.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--forwarded-allow-ips", "*"]
