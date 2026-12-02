# Configuration reference

Every setting is an environment variable, read **once at import time**
([`app/config.py`](../app/config.py)). Changing one requires a restart.

Booleans accept `1`, `true`, `yes`, `on` (case-insensitive); anything else is false.

- [Storage and session](#storage-and-session)
- [Authentication](#authentication)
- [Pipeline intake](#pipeline-intake)
- [Gate behaviour](#gate-behaviour)
- [Queue and notifications](#queue-and-notifications)
- [Azure DevOps callback](#azure-devops-callback)
- [Demo](#demo)
- [Production checklist](#production-checklist)

---

## Storage and session

| Var | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./approvals.db` | SQLAlchemy URL. compose uses `postgresql+psycopg2://…`. SQLite gets `check_same_thread=False` and `PRAGMA foreign_keys=ON`. |
| `SECRET_KEY` | `dev-insecure-change-me` | Signs the session cookie. **Set it.** Changing it invalidates every session. |
| `SESSION_MAX_AGE` | `28800` (8 h) | Lifetime of the signed session **cookie**. Note this slides: Starlette re-issues the cookie on every response, so on its own it never expires an open console. The two settings below are what actually end a session. |
| `SESSION_IDLE_MINUTES` | `30` | Sign someone out after this long with **no activity**. Enforced server-side on every request. `0` disables. |
| `SESSION_ABSOLUTE_HOURS` | `12` | Hard ceiling on a session's total life, however active. Stops a permanently-open tab staying signed in indefinitely. `0` disables. |

> Requests the console makes **on a timer** — the notification poll, `/api/auth/config`,
> `/healthz`, `/metrics` — deliberately do **not** count as activity. Without that, the
> 15-second notification poll would refresh the session forever and the idle timeout could
> never fire.
| `SESSION_HTTPS_ONLY` | `false` | Marks the session cookie `Secure`, and enables `Strict-Transport-Security`. **Set `true` behind TLS.** |
| `SESSION_EPOCH` | `0` | Global session generation. Bump it (and restart) to **log everyone out at once** — e.g. after a security event — without rotating `SECRET_KEY`. |
| `LOGIN_MAX_ATTEMPTS` | `5` | Failed logins for the same IP + username before a lockout. See [Login rate-limiting](features.md#login-rate-limiting-and-lockout). `0` disables. |
| `LOGIN_LOCKOUT_MINUTES` | `15` | How long the lockout lasts. During it, even the correct password returns HTTP 429 with `Retry-After`. |

## Authentication

| Var | Default | Meaning |
|---|---|---|
| `AUTH_MODE` | `local` | `hybrid` (Keycloak + local), `keycloak` (SSO only), or `local` (accounts only). |
| `KEYCLOAK_GROUP_SYNC` | `sync` | How a Keycloak login's groups map to service groups: `sync` (mirror + keep local grants), `owned` (token groups only), `ignore` (assign in-service). A synced group grants **nothing** until an administrator attaches a role to it. |
| `OIDC_ISSUER` | — | Realm URL **this service** can reach (discovery, tokens, JWKS). |
| `OIDC_PUBLIC_ISSUER` | — | Realm URL **the browser** uses, when it differs (compose). Leave empty otherwise. |
| `OIDC_CLIENT_ID` | `approval-gate` | Confidential client id. |
| `OIDC_CLIENT_SECRET` | — | Client secret. |
| `OIDC_SCOPES` | `openid profile email` | **Only scopes the realm defines** — an unknown one fails login with `invalid_scope`. Groups come from a client mapper, not a scope. |
| `OIDC_GROUPS_CLAIM` | `groups` | Token claim carrying group membership. |
| `ADMIN_ROLE` | `user-admin` | The role granted to the **bootstrap administrator** on an empty install. Afterwards capability follows each role's permission list, never a role's name. (`ADMIN_GROUP` is still read as a fallback for older configs.) |
| `UNMATCHED_ROLE` | `approver-admin` | The role named by the fallback stage when no policy matches and `NO_POLICY_BEHAVIOR=hold`. Its holders review the orphaned build. |

| `PUBLIC_BASE_URL` | `http://localhost:8080` | This service's browser-facing URL; builds the OIDC redirect URI. Must match the client's *Valid redirect URIs*. |
| `BOOTSTRAP_ADMIN_USER` / `BOOTSTRAP_ADMIN_PASSWORD` | *(empty)* | Local mode only. Creates one admin **when the users table is empty**. |

### Active Directory (LDAP)

Corporate AD is integrated by **federating it into Keycloak** (recommended) — see
[active-directory.md](active-directory.md). These describe the directory for the
**Settings → Integrations** panel; the bind password stays in the environment only.

| Var | Default | Meaning |
|---|---|---|
| `AD_ENABLED` | `false` | Marks AD as in use (drives the Integrations panel). |
| `AD_HOST` / `AD_PORT` | *(empty)* / `389` | Domain controller host and port (`636` for LDAPS). |
| `AD_USE_SSL` | `false` | Use LDAPS. |
| `AD_BASE_DN` | *(empty)* | Search base, e.g. `DC=corp,DC=example,DC=com`. |
| `AD_BIND_DN` / `AD_BIND_PASSWORD` | *(empty)* | Read-only service account for lookups (password: **env only**). |
| `AD_USER_FILTER` | `(sAMAccountName={username})` | Username → directory entry. |
| `AD_GROUP_ATTR` | `memberOf` | Attribute/claim carrying group membership. |

## Runtime settings (Settings screen)

Beyond these environment variables, a curated set of **runtime settings** — notification email
defaults, the default SLA target, four-eyes policy approval, re-approval-on-change, and the
password minimum length — is editable in the UI under **Settings** (needs `settings.manage`)
and stored in the database. Changes take effect immediately and are audited; security-critical
config (secrets, database, OIDC) stays in the environment. See
[features.md](features.md#runtime-settings).

## Pipeline intake

| Var | Default | Meaning |
|---|---|---|
| `INTAKE_TOKEN` | *(empty)* | Shared secret required as `X-Gate-Token` on `POST /api/checks`. **Empty disables the check** — the startup log warns. Set it for anything reachable beyond localhost. |
| `MAX_PAYLOAD_BYTES` | `262144` (256 KB) | Reject an intake whose `payload` serializes larger than this (HTTP 413). `0` disables the check. |

## Gate behaviour

| Var | Default | Meaning |
|---|---|---|
| `QUEUE_MODE` | `parallel` | `parallel` — every pending build is approvable. `fifo` — only the oldest pending build **per environment** is; the rest show *"Queued behind N"*. |
| `APPROVAL_TTL_HOURS` | `72` | Default time before a pending build expires and its gate fails. A policy's `ttl_hours` overrides it. |
| `NO_POLICY_BEHAVIOR` | `hold` | When nothing matches: `hold` (one `ADMIN_GROUP` stage), `auto_approve` (pass straight through), `reject` (intake 409s). |
| `ENVIRONMENTS` | `demoDev,demoTest,pipelineTesting` | Filter chips in the UI and autocomplete in the policy editor. Cosmetic — it does not restrict what the pipeline may send. |

## Queue and notifications

| Var | Default | Meaning |
|---|---|---|
| `QUEUE_PAGE_SIZE` | `12` | Builds per page on the queue; also the default API page size (API cap 200). |
| `NOTIFY_POLL_SECONDS` | `15` | How often the UI asks for new builds. **`0` removes the notification bar entirely.** |

## CI gate callback

The service reports each finished run's decision back to whatever is waiting on the gate.
**Azure DevOps** is the default; a **generic signed webhook** covers any other CI (GitHub
Actions, GitLab, Jenkins…). See [CI gate providers](pipeline-integration.md#ci-gate-providers).

| Var | Default | Meaning |
|---|---|---|
| `DEFAULT_GATE_PROVIDER` | `azure_devops` | Provider used when a build's callback names none. `azure_devops` or `webhook`. A build overrides it per-callback with `callback.provider`. |
| `ADO_MOCK` | `false` | `true` = never call out, just log what would have been sent (`callback_state` becomes `mocked`). Applies to every provider. |
| `ADO_TIMEOUT_SECONDS` | `20` | HTTP timeout for the callback. |
| `ADO_VERIFY_SSL` | `true` | Set `false` only for a self-signed internal Azure DevOps Server. Also governs OIDC discovery. |
| `ADO_ALLOWED_CALLBACK_HOSTS` | *(empty)* | SSRF guard: comma-separated hostnames the callback (ADO `planUrl` **or** webhook `url`) may target. Empty = no host restriction (the scheme is always limited to http/https). **Set it in production** to your CI host. |
| `CALLBACK_ENC_KEY` | *(empty)* | Fernet key (urlsafe-base64, 32 bytes) encrypting the callback token at rest. Empty = derived from `SECRET_KEY`. Prefer a dedicated, rotatable key. |
| `CALLBACK_MAX_ATTEMPTS` | `8` | Total automatic delivery attempts (incl. the first) before the scheduler gives up; an admin can still retry by hand. |
| `CALLBACK_RETRY_BASE_SECONDS` | `30` | Base of the exponential backoff between retries (capped at 1 h). |

## Background scheduler

| Var | Default | Meaning |
|---|---|---|
| `SCHEDULER_ENABLED` | `true` | Run the in-process loop that retries failed callbacks, expires overdue runs, and sends reminders. Disable if you use cron or run multiple workers (only one should schedule). |
| `SCHEDULER_INTERVAL_SECONDS` | `30` | How often the loop wakes. |
| `REMINDER_BEFORE_HOURS` | `12` | Send an "expiring soon" notification when a pending run is within this many hours of its TTL. `0` disables reminders. |

## Outbound notifications

All optional and off unless configured. Events: `created`, `stage_open`, `decided`,
`expiring`, `escalated` (selected by `NOTIFY_EVENTS`).

| Var | Default | Meaning |
|---|---|---|
| `NOTIFY_WEBHOOK_URL` | *(empty)* | Generic JSON `POST` of each event. |
| `NOTIFY_SLACK_WEBHOOK_URL` | *(empty)* | Slack incoming-webhook URL (posts a text message). |
| `NOTIFY_EVENTS` | `created,stage_open,decided,expiring,escalated` | Which events to emit. |
| `NOTIFY_TIMEOUT_SECONDS` | `10` | HTTP/SMTP timeout for a notification. |
| `SMTP_HOST` / `SMTP_PORT` | *(empty)* / `587` | SMTP server for email notifications. |
| `SMTP_USER` / `SMTP_PASSWORD` | *(empty)* | SMTP credentials (blank = no auth). |
| `SMTP_STARTTLS` | `true` | Use STARTTLS. |
| `NOTIFY_EMAIL_FROM` | *(empty)* | From address; email is sent only when this and `SMTP_HOST` are set. |
| `SLACK_SIGNING_SECRET` | *(empty)* | Enables **interactive** Slack Approve/Reject buttons; used to verify Slack's request signature on `/api/integrations/slack/interactions`. See [Slack interactive approvals](features.md#slack-interactive-approvals). |
| `SLACK_BOT_TOKEN` | *(empty)* | Bot token (`xoxb-…`) used to resolve the clicking Slack user's email via `users.info`. |

## Metrics and schema

| Var | Default | Meaning |
|---|---|---|
| `METRICS_ENABLED` | `true` | Expose Prometheus text metrics at `/metrics` (unauthenticated — scrape from inside the network). |
| `AUTO_CREATE_TABLES` | `true` | Create missing tables on startup (dev/SQLite). **Set `false` in production** and manage the schema with Alembic (`alembic upgrade head`). Never alters existing tables. |

## Demo

| Var | Default | Meaning |
|---|---|---|
| `SEED_DEMO` | `true` | On: demo policies, groups and a few queued builds (plus local accounts in local mode). **Off: start completely empty.** |

> The pipeline/Azure-DevOps simulator is **not** part of the service — it is the standalone
> [`scripts/`](../scripts/), run against a live gate. The service ships no build-injection
> endpoint and no callback sink.

---

## Production checklist

```yaml
SECRET_KEY: "<32+ random bytes>"          # not the default (refused in keycloak mode)
SESSION_HTTPS_ONLY: "true"                # behind TLS
AUTH_MODE: "keycloak"                     # never local
INTAKE_TOKEN: "<random secret>"           # never empty
ADO_ALLOWED_CALLBACK_HOSTS: "azuredevops.example.com"   # SSRF allowlist
SEED_DEMO: "false"                        # no demo policies or accounts
ADO_MOCK: "false"                         # really report to Azure DevOps
NO_POLICY_BEHAVIOR: "hold"                # never auto-pass an unmatched build
DATABASE_URL: "postgresql+psycopg2://…"   # not SQLite
PUBLIC_BASE_URL: "https://…"              # matches the Keycloak redirect URI
AUTO_CREATE_TABLES: "false"               # manage schema with Alembic
CALLBACK_ENC_KEY: "<Fernet key>"          # dedicated key for callback-token encryption
```

The service **refuses to start** with the default `SECRET_KEY` while `AUTH_MODE=keycloak`
(a forgeable session cookie is a full auth bypass). The startup log otherwise states the
effective mode and warns about the dangerous ones:

```
approval: auth=keycloak queue=parallel ado_mock=False no_policy=hold
approval: WARNING AUTH_MODE=local — seeded username/password accounts are active…
approval: WARNING INTAKE_TOKEN is empty — POST /api/checks is unauthenticated.
```

Two more settings deserve a second look before going live:

- **`ADO_ALLOWED_CALLBACK_HOSTS` empty** leaves the outbound callback able to target any
  http(s) host the intake payload names. It is gated by `INTAKE_TOKEN`, but set the
  allowlist to your Azure DevOps host so a leaked token can't turn the gate into an SSRF
  proxy.
- **`NO_POLICY_BEHAVIOR=auto_approve`** means a deleted or mistyped policy silently passes
  every unmatched build. Only use it if the pipeline calls the gate solely for builds that
  genuinely need one.

The pipeline/Azure-DevOps simulator ([`scripts/`](../scripts/)) is not part of the service
and nothing needs disabling — it does not run in the container.
