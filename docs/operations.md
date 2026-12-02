# Operations

Running this thing in anger.

- [Deploying](#deploying)
- [The queue](#the-queue)
- [Notifications](#notifications)
- [Callback delivery](#callback-delivery)
- [Expiry and cancellation](#expiry-and-cancellation)
- [Scaling](#scaling)
- [Backup and data retention](#backup-and-data-retention)
- [Observability](#observability)
- [Troubleshooting](#troubleshooting)
- [Known limitations](#known-limitations)

---

## Deploying

Container: Python 3.12 slim, non-root (`uid 10001`), one uvicorn worker with
`--proxy-headers`, health check on `/healthz`.

Behind a reverse proxy, forward `X-Forwarded-Proto` and `X-Forwarded-For` — `--proxy-headers`
is already on, and `PUBLIC_BASE_URL` must be the externally visible URL or the OIDC redirect
will not match the Keycloak client.

Work through the [production checklist](configuration.md#production-checklist) before going
live. The settings most often left wrong are `SECRET_KEY` (the default is refused in
keycloak mode), `INTAKE_TOKEN` (empty means anyone can inject builds), and
`ADO_ALLOWED_CALLBACK_HOSTS` (empty leaves the callback able to reach any host).

**Schema is created with `create_all()` — there are no migrations.** The first schema change
against a live database needs Alembic or a hand-written migration. Plan for it before you
accumulate history worth keeping.

---

## The queue

`QUEUE_MODE` decides whether builds can be worked in parallel:

- **`parallel`** (default) — every pending build is approvable.
- **`fifo`** — only the oldest pending build **per environment** is approvable; the rest
  show *"Queued behind N"* until it clears. Use when deploys to one environment must be
  serialized.

FIFO is per environment, not global: `demoTest` and `demoDev` progress
independently.

The queue is paginated at `QUEUE_PAGE_SIZE`, with filters carried across pager links and
out-of-range pages clamped rather than erroring.

---

## Notifications

The UI polls `GET /api/notifications` every `NOTIFY_POLL_SECONDS` and shows a bar when new
builds have arrived, flagging the ones awaiting *that* person's approval. It replaced a
blunt full-page reload, so the queue is never reloaded underneath someone mid-review.

The poller stops on a `401` (signed out), after five consecutive failures, and pauses while
the tab is hidden. `NOTIFY_POLL_SECONDS=0` removes the bar entirely.

---

## UI preferences

Two per-browser display preferences, stored in `localStorage`. They are **client-side
only** — nothing is sent to the server, and they are per browser/device, not per account.
Neither needs configuration.

**Theme** — a toggle in the top bar (present even on the login page) cycles
**follow-system → light → dark**. "Follow system" respects the OS setting via
`prefers-color-scheme`; light and dark override it. The choice is applied in `<head>`
before the page paints, so there is no flash of the wrong theme on load
(`localStorage` key `ag-theme`).

**Queue layout** — a **Grid / List** switch above the queue. Grid (default) is the card
view; List is one dense row per build, dropping the service chips for compactness (they
remain in grid view and on the run page). Switching neither reloads nor navigates
(`localStorage` key `ag-queue-view`).

To reset either, clear site data for the origin, or run in the browser console:
`localStorage.removeItem('ag-theme')` / `localStorage.removeItem('ag-queue-view')`.

Cost is one indexed `MAX(id)` per poll per open tab, plus an eligibility check for each new
build (capped at 20). At default settings that is negligible; if you have hundreds of
simultaneous tabs, raise the interval.

---

## Callback delivery

**The decision and its delivery are tracked separately, on purpose.** A human decision is a
fact; failing to transmit it must not silently discard or replay it. So a run is marked
decided regardless, and `callback_state` records what happened:

| State | Meaning | Action |
|---|---|---|
| `none` | run still open, or it carried no callback coordinates | none |
| `sent` | Azure DevOps accepted the event | none |
| `mocked` | `ADO_MOCK=true` — logged, not sent | none |
| `failed` | delivery failed | **retry from the run page** (admins) |

A `failed` callback means **Azure DevOps is still waiting** while this service considers the
build decided. Until it is retried successfully, the pipeline stays blocked until its own
check timeout fires.

There is **no automatic retry** — no background scheduler exists. Watch for `failed` and
retry from the run page or `POST /api/runs/{id}/callback/retry`.

To find stuck ones:

```sql
SELECT id, external_key, status, callback_state, callback_attempts, callback_detail
FROM approval_runs
WHERE callback_state = 'failed'
ORDER BY completed_at DESC;
```

---

## Expiry and cancellation

Pending builds past `expires_at` are flipped to `expired` and their gate is **failed**.

Expiry is detected on **read paths** — the queue page and `GET /api/runs` — not by a
scheduler. A completely idle service will not expire anything until someone looks. That is
fine for a console, but it means "expired" timestamps reflect first observation, not the
exact TTL boundary. If you need punctual expiry, poll `GET /api/runs` from cron.

TTL comes from the policy's `ttl_hours`, else `APPROVAL_TTL_HOURS`, measured from
`requested_at`.

Admins can **cancel** a pending run from its page, which skips the remaining stages and
fails the gate. Cancellation is recorded in the decision trail with a note.

---

## Scaling

The `Dockerfile` runs **one worker** deliberately.

Safe across processes:
- run completion (guarded `UPDATE … WHERE status='pending'`)
- double-vote prevention (unique constraint on `(run_stage_id, voter_key)`)

Not verified across processes:
- **FIFO ordering.** `queue_position` reads and then acts without a lock, so two workers
  could in principle each let a different build through in `fifo` mode.

So: with `QUEUE_MODE=parallel` and Postgres, replicas should be correct. With `fifo`, stay
on one worker until that path is hardened.

Performance is dominated by the queue page's per-environment position lookups, which are
computed once per environment per page rather than once per run.

---

## Backup and data retention

Everything lives in `DATABASE_URL`. Back it up.

Rows accumulate — nothing is ever deleted. `approval_runs.payload` holds the full release
preview (commits, PR description), so growth is driven by build volume, not just count.
There is no built-in pruning; if you need it, delete decided runs older than N months.
`run_stages` and `decisions` cascade from their run; `user_groups` cascades from its user
or group.

**`approval_runs.callback` contains the Azure DevOps `authToken` in plaintext.** Anyone with
database access can complete a gate. Encrypt at rest before production, and treat database
backups accordingly.

---

## Observability

Structured stdout logging, level INFO:

```
2026-07-23 15:00:42 INFO    approval.seed: seeded 3 approval policies
2026-07-23 15:00:42 INFO    approval: auth=keycloak queue=parallel ado_mock=False …
2026-07-23 15:02:14 INFO    approval.web: login: lead (role=approver groups=demo-approvers-teamlead)
2026-07-23 15:03:01 INFO    approval.ado: reported result=succeeded to https://…
2026-07-23 15:04:55 WARNING approval.ado: ADO callback to https://… failed: …
```

Loggers: `approval`, `approval.web`, `approval.ado`, `approval.seed`, `approval.rbac`.
Callback tokens are redacted (`***`) wherever a callback dict is logged.

`GET /healthz` returns `{"status":"ok","auth":"<mode>"}` — a liveness check only; it does
not test the database or Keycloak.

There are no metrics endpoints. The queue counts on the dashboard, and
`GET /api/runs?status=…`, are the available signals.

---

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| Pipeline gets `401` from `/api/checks` | `X-Gate-Token` missing or does not match `INTAKE_TOKEN` |
| Pipeline gets `409` from `/api/checks` | `NO_POLICY_BEHAVIOR=reject` and no policy matched |
| Build appears with one *"Unmatched build — admin review"* stage | no policy matched; `NO_POLICY_BEHAVIOR=hold` |
| Build sails through with no approval | matching policy has **no stages**, or `NO_POLICY_BEHAVIOR=auto_approve` |
| Approver refused on a stage they should clear | group name mismatch — [the typo trap](policies.md#watch-for-a-stage-naming-a-group-nobodys-in) |
| Everyone is a `viewer` | the token carries no `groups` — [check the mapper](authentication.md#troubleshooting) |
| Nobody can approve; stage names a real group | that group's members must sign out and back in after being added |
| Run says `approved` but the pipeline is still waiting | `callback_state = failed` — retry it |
| Build stuck at the front of a FIFO queue | it is `pending` and undecided; approve, reject or cancel it |
| Duplicate builds in the queue | the pipeline is sending a different `externalKey` per retry |
| Nothing expires | expiry runs on read paths — open the queue, or poll `GET /api/runs` |
| Notification bar never appears | `NOTIFY_POLL_SECONDS=0`, or the client marker was never established |
| Keycloak container exits at boot | realm import failed — [editing the realm export](authentication.md#editing-the-realm-export) |

**First two things to check for any permission question:** `GET /api/me` (who the service
thinks you are) and `GET /api/runs/{id}/eligibility` (why it refused).

---

## Known limitations

Honest list of what this does not do yet.

- **FIFO is not verified under multi-worker concurrency** — keep `fifo` on one worker.
- **The scheduler runs in-process** — with multiple workers, only one should have
  `SCHEDULER_ENABLED=true` (or drive expiry/retry from cron).
- **Bulk Keycloak sync needs a service account** — the client must have
  `serviceAccountsEnabled` and the realm-management `view-users` / `query-groups` roles;
  without them the button reports a clear error and per-login sync still works.
- **The admin policy/group lists are not paginated** (users are) — fine for tens.
- **The OIDC handshake is not covered by the test suite** (it needs a live realm); it is
  verified manually against `docker compose up`.

Resolved this round: database migrations (Alembic), callback tokens encrypted at rest,
automatic callback retry with backoff, punctual expiry + reminders (scheduler), outbound
notifications (webhook / Slack / email), and an exportable audit log.
