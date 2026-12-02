# Approval Gate service

A **deployment-approval console** that sits outside your CI/CD pipeline. When a build
reaches a gate, the pipeline reports it here; approvers sign in — with a **local account**
by default, or **Keycloak (OIDC)** when it's configured — review the full release detail
(services and version bumps, work items, PR, commits), and clear it stage by stage.
**Once every stage has its approvals, the service reports back to Azure DevOps and the
build continues.**

The pipeline sends **no approval rules** — only facts about the build. How many stages there
are, which group clears each one, and how many approvals each needs are **admin-authored
policies** in this service's UI, changed without touching the pipeline.

> **Standalone.** Your existing pipeline is never modified.
> Both ends of the Azure DevOps contract are simulated by standalone scripts in
> [`scripts/`](scripts/), so the whole loop runs with no Azure DevOps and no pipeline changes.

---

## Run it

```bash
docker compose up --build
```

| URL | What |
|---|---|
| <http://localhost:8080> | **the console** — an Angular Material SPA. Sign in with a local account, or Keycloak when it's configured |
| <http://localhost:8080/api/docs> | API reference |
| <http://localhost:8081> | Keycloak admin (`admin` / `admin`) |

The UI is a single-page app (`frontend/`, **Angular 22 + Angular Material**, built with
**Node 24 LTS**). It is a **separate service**: an nginx image serves the bundle and
reverse-proxies the API to the backend, so the two deploy independently while the console
stays on one origin — the session cookie just works, with no CORS and no tokens in the
browser. See [frontend.md](docs/frontend.md#two-services). Policies, groups, users, the audit trail and delegations all
live in the SPA; the nav only shows what your role allows.

Push a build with the simulator, then sign in as `lead` / `lead`, approve, and watch it move
to the next stage:

```bash
python scripts/push_builds.py --token dev-intake-token
```

Full tour, demo accounts and a clean-start guide: **[docs/setup.md](docs/setup.md)**.

```bash
# no Docker: SQLite, local accounts — nothing else needed
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000     # the backend
# then, for the UI, in another shell:
cd frontend && npm install && npm start            # http://localhost:4200
```

Without a frontend build the root path serves a short placeholder (the JSON API still
works). To develop the SPA against that backend, run it with live reload:

```bash
cd frontend && npm install && npm start      # http://localhost:4200, proxies /api to :8080
```

---

## How it works

```
                    pipeline reports a build (facts only)
                                  │
                    POST /api/checks  { pipeline, environment, branch,
                                        payload, callback }
                                  │
                      ┌───────────▼───────────┐
                      │  policy matching      │  glob on pipeline/env/branch,
                      │  (admin-authored)     │  highest priority, then most specific
                      └───────────┬───────────┘
                                  │  stages are SNAPSHOT onto the run
        ┌─────────────────────────▼─────────────────────────┐
        │ Stage 1  Team lead      1 × demo-approvers-teamlead   ← active
        │ Stage 2  Security       2 × demo-approvers-security   ← waiting
        │ Stage 3  Release mgr    1 × demo-approvers-releasemgr ← waiting
        └─────────────────────────┬─────────────────────────┘
                                  │  each stage needs its quorum before the next opens
                                  │  any rejection ends the run here
                                  ▼
             POST TaskCompleted {succeeded|failed} → Azure DevOps
```

Four ideas carry most of the design:

- **Policies decide, the pipeline reports.** Changing an approval flow is an admin action
  here, not a pipeline commit.
- **Stages are snapshotted at intake.** Editing a policy never rewrites builds already in
  the queue, so an in-flight approval cannot shift under the approvers.
- **Groups bind by name.** A stage's approver group is matched against the `groups` claim in
  the approver's token — no registry, no sync, no restart.
- **Decisions and their delivery are separate.** A decision we could not transmit is still a
  decision; it is recorded, and the callback is retryable.

---

## Documentation

| Doc | What's in it |
|---|---|
| **[setup.md](docs/setup.md)** | Demo tour, starting clean, configuring everything by hand |
| **[features.md](docs/features.md)** | Audit log, delegation, time-windows, notifications, retries, metrics, migrations |
| **[policies.md](docs/policies.md)** | Policies, stages, quorums, how a group binds to a stage, matching rules |
| **[authentication.md](docs/authentication.md)** | Keycloak, local mode, users, groups, roles (incl. auditor), troubleshooting |
| **[pipeline-integration.md](docs/pipeline-integration.md)** | The Azure DevOps contract, the standalone simulator scripts, curl recipes |
| **[api.md](docs/api.md)** | Every endpoint, request and response |
| **[frontend.md](docs/frontend.md)** | The Angular console: how it's served, developing it, roles, theming |
| **[configuration.md](docs/configuration.md)** | Every environment variable + production checklist |
| **[operations.md](docs/operations.md)** | Deploying, callback failures, expiry, scaling, troubleshooting |
| **[architecture.md](docs/architecture.md)** | Data model, lifecycle, state machines, concurrency, module map |
| **[development.md](docs/development.md)** | Tests, layout, conventions, gotchas |

---

## Tests

```bash
pip install -r requirements.txt pytest
pytest tests -q
```

171 tests, SQLite-backed, no Keycloak or Docker needed — policy matching and precedence,
group-name binding, service-owned RBAC (groups, membership, roles), Keycloak group sync,
hybrid auth, session binding and force-logout, intake idempotency, stage snapshots, quorum,
group enforcement, separation of duties, double-vote prevention, rejection/expiry/cancel,
FIFO queueing, intake authentication + SSRF/payload guards, clean-start behaviour, queue
pagination, the notification feed, the JSON API behind the Angular console (with its role
guards), SPA routing, and the full push → approve → callback round trip.

The Keycloak handshake is not covered by these — it needs a live realm, and is verified
against `docker compose up`. See [development.md](docs/development.md#what-the-tests-cover).

---

## Status

Working end to end and verified against the full compose stack. Before production, read
[operations.md § Known limitations](docs/operations.md#known-limitations) — the notable ones
are **no database migrations**, **callback tokens stored in plaintext**, and **no automatic
retry of a failed callback**.

Keep the native Azure DevOps *Approvals* check alongside this during rollout, so an outage
here cannot block deploys.
