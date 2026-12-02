# Development

- [Getting set up](#getting-set-up)
- [Running the tests](#running-the-tests)
- [What the tests cover](#what-the-tests-cover)
- [Project layout](#project-layout)
- [Conventions](#conventions)
- [Adding things](#adding-things)
- [Gotchas](#gotchas)

---

## Getting set up

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt pytest    # Windows
# source .venv/bin/activate && pip install -r requirements.txt pytest

uvicorn app.main:app --reload --port 8000     # the backend
```

Defaults give SQLite and `AUTH_MODE=local` with seeded accounts (passwords equal
usernames) — so the backend runs with no Keycloak, no Postgres and no Azure DevOps.
Push builds with `python scripts/push_builds.py`.

The backend speaks JSON; the console is a **separate service**. For UI work, run the
Angular dev server alongside — it proxies to the backend and shares the same session
cookie:

```bash
cd frontend && npm install && npm start      # http://localhost:4200 (proxy in proxy.conf.json)
```

Needs **Node 24 LTS** (or 22.22+); the toolchain is Angular 22 on TypeScript 6.
Details in [frontend.md](frontend.md).

> `psycopg2-binary` only ships wheels for supported Python versions; the container uses
> 3.12. On a newer interpreter the install can fail to build. Tests use SQLite, so install
> everything **except** `psycopg2-binary` locally if that happens.

For the full stack including Keycloak, see [setup.md](setup.md).

---

## Running the tests

```bash
pytest tests -q
```

170 tests, SQLite-backed, no Keycloak or Docker needed. They run in about 100 seconds — the
bulk of that is PBKDF2 at 200 000 iterations hashing seeded passwords.

Fixtures ([`tests/conftest.py`](../tests/conftest.py)):

| Fixture | Gives you |
|---|---|
| `fresh_db` *(autouse)* | schema dropped and recreated per test |
| `db` | a plain session, for testing `service.py` / `policy.py` directly |
| `client` | `TestClient` with demo policies and accounts seeded, **queue emptied** |
| `make_user`, `make_role`, `make_policy`, `check_body` | builders |

Environment is set at the **top of `conftest.py`, before any `app.*` import**, because
`config.Settings` reads `os.environ` at import time. Per-test overrides use
`monkeypatch.setattr(settings, …)`.

---

## What the tests cover

| File | Tests | Area |
|---|---|---|
| [`test_security.py`](../tests/test_security.py) | 20 | URL sanitization at the API boundary, SECRET_KEY guard, login timing, SSRF allowlist, payload cap |
| [`test_flow.py`](../tests/test_flow.py) | 20 | the state machine: intake idempotency, stage snapshots, quorum, ordering, rejection, expiry, cancel, FIFO — **and that no administrator can clear a stage** |
| [`test_features.py`](../tests/test_features.py) | 20 | audit trail, delegation, approval windows, notifications, callback retry/backoff, metrics, role separation over HTTP |
| [`test_rbac.py`](../tests/test_rbac.py) | 19 | permissions come from roles, the built-in role boundaries, groups granting roles in bulk, Keycloak sync, lockout guard rails |
| [`test_json_api.py`](../tests/test_json_api.py) | 22 | the SPA's JSON surface: sign-in, policy/stage CRUD, dry-run, role and group CRUD, users, assignments, audit, delegations, metrics, and the permission guard on each |
| [`test_groups.py`](../tests/test_groups.py) | 15 | role-name binding — case, paths, near-misses, the typo trap |
| [`test_api.py`](../tests/test_api.py) | 15 | HTTP surface: intake auth, session-gated reads, decisions, route ordering, callback delivery and retry |
| [`test_visibility.py`](../tests/test_visibility.py) | 7 | policy-scoped visibility: only `run.view_all` lifts the scoping |
| [`test_policy.py`](../tests/test_policy.py) | 7 | policy matching: priority, specificity, globs, explicit key, no match |
| [`test_sessions.py`](../tests/test_sessions.py) | 11 | session binding to a stable identity, per-user and global epochs, force-logout, idle timeout, absolute cap, and that background polling does **not** keep a session alive |
| [`test_seed.py`](../tests/test_seed.py) | 6 | seeding, clean-start behaviour, and the built-in roles' permissions |
| [`test_spa.py`](../tests/test_spa.py) | 4 | the SPA shell owns the root, deep links fall through, reserved prefixes still 404 |

**Not covered:** the Keycloak OIDC handshake, which needs a live realm. It is verified
manually against `docker compose up` by driving the real login for every demo user and
checking the resulting permissions and stage rights.

The **roles migration** is verified separately against a database built at the previous
revision, upgraded, and inspected — the data migration that turns flag-based groups into
roles is the risky part, not the DDL.

Two tests exist because they caught real bugs, and are named so they cannot regress
silently:

- `test_first_build_on_an_empty_queue_is_announced` — `since=0` was once overloaded to mean
  both "establish a baseline" and "the queue was empty", so a user watching an empty queue
  was never told about the first build.
- `test_cancel_route_is_not_swallowed_by_the_action_route` — `/runs/{id}/{action}` is a
  catch-all on that path shape and must stay registered **after** `/cancel` and
  `/callback/retry`.

---

## Project layout

```
app/
  main.py         app factory, lifespan (create tables + seed), middleware, routers
  config.py       every setting, read from the environment at import time
  db.py           engine / session / Base; SQLite foreign-key pragma
  util.py         naive-UTC clock, group-name normalization
  models.py       the twelve tables

  policy.py       matching + flattening to stage specs
  service.py      the state machine
  ado.py          the TaskCompleted callback
  crypto.py       Fernet encryption of the callback token at rest
  rbac.py         roles, groups, assignments, Keycloak group sync
  security.py     auth seam (local + OIDC), sessions and epochs
  oidc.py         Keycloak handshake
  audit.py        append-only trail
  delegation.py   out-of-office cover
  window.py       business-hours gating
  notify.py       webhook / Slack / SMTP fan-out
  scheduler.py    callback retries, expiry, reminders
  metrics.py      Prometheus text format

  permissions.py  the permission catalogue + the built-in roles
  api.py          JSON API — intake, queue, decisions, sign-in
  api_admin.py    JSON API — policies, roles, groups, users, audit, delegations, metrics
  spa.py          serves the built Angular app + client-side-route fallback
  headers.py      security response headers (CSP, nosniff, frame-ancestors)
  web.py          the redirect-based auth endpoints (OIDC flow + logout)
  spa/            the built Angular bundle (created by the Docker build)

frontend/         the Angular 22 + Material console — see frontend.md
  src/app/core/       services, guards, interceptor, models
  src/app/shell/      sidenav + toolbar chrome
  src/app/features/   one folder per screen

migrations/       Alembic (alembic upgrade head)

scripts/          standalone simulator (not part of the service)
  push_builds.py         POSTs builds to /api/checks
  ado_callback_server.py receives the TaskCompleted callback

keycloak/
  realm-export.json    demo realm: client, mapper, groups, users
  realm-minimal.json   clean realm: client + mapper only

Dockerfile                 two-stage: Node builds the SPA, Python serves it
docker-compose.yml         demo stack (Postgres + Keycloak + app)
docker-compose.clean.yml   overlay for an empty stack
tests/
docs/
```

Architecture and rationale: [architecture.md](architecture.md).

---

## Conventions

- **Route handlers stay thin.** Every state transition lives in `service.py`; every matching
  decision in `policy.py`. If a handler is making a domain decision, it is in the wrong file.
- **Comments explain *why*.** The code says what it does; comments cover the non-obvious
  reasoning — why the callback is sent after claiming the row, why stages are snapshotted.
- **Naive UTC everywhere.** Every `DateTime` column is naive UTC via `util.utcnow()`. Do not
  mix in aware datetimes.
- **Settings are read once at import.** No runtime reconfiguration; tests use `monkeypatch`.
- **User-facing strings are written for the approver.** `can_act` returns a reason shown
  verbatim in the UI and in `409` responses — keep them specific and actionable.
- **No new dependencies without a reason.** Current set: FastAPI, uvicorn, Jinja2,
  SQLAlchemy, psycopg2, python-multipart, itsdangerous, httpx, Authlib.

---

## Adding things

**A new setting** — add it to `config.py` with a comment saying what it is for, document it
in [configuration.md](configuration.md), and give it a default that is safe in production.

**A new API route** — remember `/api/runs/{run_id}/{action}` is a catch-all on that path
shape. Anything of the form `/api/runs/{id}/<something>` must be registered **before** it in
`api.py`. There is a test for this.

**A new stage rule** — it belongs in `service.can_act` (permission) or `service.cast_vote`
(transition), not in a route. Add the refusal wording to `can_act` so the UI and API agree.

**A new page** — use `templating.page(request, name, user, nav=…)` so it gets the shared
context (flash, settings, mock flag). Add a rendering test.

**A schema change** — there are no migrations. Adding a nullable column works with
`create_all()` on a fresh database but **not** on an existing one. Introduce Alembic before
the first change against real data.

---

## Gotchas

**Route ordering.** As above — the catch-all action route swallows sibling paths.

**`SEED_DEMO` gates everything.** Off means no policies, no users, no runs. The `client`
fixture keeps it on and empties the queue instead.

**`externalKey` is the idempotency key.** Re-sending one refreshes the existing run rather
than creating a new one. Tests and manual pushes need unique keys, or nothing appears to
happen.

**Keycloak realm imports are brittle.** Unknown JSON keys — including comment keys — abort
the import and stop Keycloak from starting. See
[authentication.md](authentication.md#editing-the-realm-export).

**Secure cookies over plain HTTP.** Keycloak issues `AUTH_SESSION_ID` as `Secure`. Browsers
make an exception for `localhost`; scripted clients (`curl`, `urllib`) do not, so headless
OIDC login against `http://localhost` fails with *"Cookie not found"* unless the client is
told to send secure cookies anyway.

**Grid alignment in forms.** Labels wrap to different heights, so inputs are aligned by
`margin-top:auto` inside stretched flex labels — never by fixed heights or offsets, which
drift the moment a label wraps.
