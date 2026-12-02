# Feature guide

Reference for the capabilities beyond the core gate. Configuration for each is in
[configuration.md](configuration.md).

- [Roles at a glance](#roles-at-a-glance)
- [My-approvals inbox](#my-approvals-inbox)
- [Bulk queue actions](#bulk-queue-actions)
- [Real-time queue (SSE)](#real-time-queue-sse)
- [Comment threads](#comment-threads)
- [Escalation to a fallback role](#escalation-to-a-fallback-role)
- [Risk-based auto-approve](#risk-based-auto-approve)
- [Login rate-limiting and lockout](#login-rate-limiting-and-lockout)
- [Tamper-evident audit (hash chain)](#tamper-evident-audit-hash-chain)
- [Audit log](#audit-log)
- [Deeper analytics](#deeper-analytics)
- [Programmatic API tokens](#programmatic-api-tokens)
- [Arabic / RTL localization](#arabic--rtl-localization)
- [Runtime settings](#runtime-settings)
- [Change-freeze calendars](#change-freeze-calendars)
- [SLA tracking & breach alerts](#sla-tracking--breach-alerts)
- [Re-approval on change](#re-approval-on-change)
- [Per-policy callback](#per-policy-callback)
- [Four-eyes policy changes & policy-as-code](#four-eyes-policy-changes--policy-as-code)
- [Bulk import/export & backup/restore](#bulk-importexport--backuprestore)
- [Notification preferences & per-approver email](#notification-preferences--per-approver-email)
- [Account self-service (password)](#account-self-service-password)
- [Delegation (out-of-office)](#delegation-out-of-office)
- [Approval time-windows](#approval-time-windows)
- [Outbound notifications](#outbound-notifications)
- [Slack interactive approvals](#slack-interactive-approvals)
- [Reliability: retries, expiry, reminders](#reliability-retries-expiry-reminders)
- [Encryption at rest](#encryption-at-rest)
- [Bulk Keycloak sync](#bulk-keycloak-sync)
- [Policy dry-run](#policy-dry-run)
- [Metrics](#metrics)
- [Migrations](#migrations)

---

## Roles at a glance

Capability comes from **permissions**, and a **role** is a named bundle of them — which is
also what a policy stage names as its approvers. Roles are created and edited in the
console. Details in
[authentication.md](authentication.md#roles-permissions-and-groups).

| Built-in role | Scope |
|---|---|
| **user-admin** | users, groups, roles and interface translations — nothing operational, not even the queue |
| **policy-admin** | policies only |
| **approver-admin** | the queue: see every run, cancel, retry callbacks — but **cannot approve** |
| **auditor** | read-only view of everything, with no action available anywhere |
| *your approver roles* | clear the stage that names them |

**No administrative override:** clearing a stage takes `run.approve` *and* the role the
stage names. Managing policies or users grants neither.

---

## My-approvals inbox

The queue's **My approvals** toggle (and `GET /api/runs/mine`) narrows the board to just the
builds waiting on *your* decision right now — the active stage names a role you hold and you
haven't already voted. It's the "what do I need to do" view, distinct from the full queue an
`approver-admin` sees. Only shown to people who can approve.

---

## Bulk queue actions

In the queue's **list** view, tick the actionable builds and a bar offers **Approve**,
**Reject** and **Cancel** across the whole selection (`POST /api/runs/bulk/{action}` with
`{ids, note}`). Every run is still checked **individually** — permission, eligibility, the
stage you're on — so a bulk approve clears exactly the stages you could have cleared one by
one. The response reports per-run `applied`/`total` with a reason for any that were skipped.

---

## Real-time queue (SSE)

The queue subscribes to `GET /api/stream` (Server-Sent Events) and refreshes the instant a
build arrives or changes, instead of polling. The stream is a passive path (it never extends
your session), re-resolves your permissions on every tick, and degrades gracefully — if the
connection drops the browser reconnects, and if SSE is unavailable the manual refresh still
works. nginx passes it through unbuffered (`proxy_buffering off`, `X-Accel-Buffering: no`).

---

## Comment threads

Every run has a **Discussion** thread (`GET`/`POST /api/runs/{id}/comments`). Anyone who can
see the build can leave context for the other approvers — *"checked the change ticket, safe
to proceed"* — and comments are part of the record shown on the run page. Posting is audited.

---

## Escalation to a fallback role

Distinct from reminders (which nudge the *same* approvers): a policy can set **Escalate after
N hours** and a **fallback role**. If the active stage sits unactioned past the window, the
scheduler widens the audience — it notifies the fallback role (a `escalated` notification) so
someone else can step in, and marks the run `escalated` so it fires only once. The window is
snapshotted onto the run at intake, like the approval window.

---

## Risk-based auto-approve

A policy can **auto-approve low-risk builds** so they clear the gate instantly with no human
stage. The conditions are ANDed: **max services changed**, **require no work items**, and a
**branch pattern**. A build meeting *every* condition is approved at intake and recorded with
a `run.auto_approved` audit event naming the reason; anything over the threshold falls through
to the normal stages. Off by default — turn it on only when you trust the criteria completely.

---

## Login rate-limiting and lockout

Repeated failed logins for the same IP + username are throttled: after
`LOGIN_MAX_ATTEMPTS` failures the account is locked for `LOGIN_LOCKOUT_MINUTES`, and even the
correct password is refused (HTTP 429 with `Retry-After`) until the window passes. A single
successful login clears the counter. In-process (single-worker assumption); front it with a
gateway limiter for a multi-worker deployment.

---

## Tamper-evident audit (hash chain)

Each audit event is **hash-chained** to the one before it (SHA-256 over the event's canonical
JSON plus the previous `entry_hash`). Editing, deleting or inserting a row after the fact
breaks the chain. **Audit → Verify integrity** (`GET /api/audit/verify`) recomputes the whole
chain and reports `ok`, the number of events checked, and the id of the first break if any.

---

## Audit log

An append-only trail on the console's **Audit** page (anyone holding `audit.view`), covering
decisions, run lifecycle, callbacks, and administrative actions (policy/role/user/group/
membership/delegation changes, bulk sync). Filter by action, and **export to CSV** at
`/api/audit.csv`. Actions are stable slugs — `run.created`, `stage.approved`,
`run.approved`, `policy.deleted`, `membership.added`, `delegation.created`, … — so the CSV
is easy to pivot for compliance reporting. Rows are never updated or deleted by the app.

---

## Deeper analytics

Beyond the dashboard summary, the **Analytics** page (`GET /api/analytics?days=N`, needs
`dashboard.view`) reports completion-time **percentiles** (p50/p90/p99, plus avg and max), a
daily **throughput trend**, and **per-policy** and **per-approver** breakdowns over the chosen
window (7 / 30 / 90 days). It answers "how long are builds really waiting, and who's carrying
the load."

---

## Programmatic API tokens

Any user can mint **API tokens** at **/tokens** (`agk_…`, `POST /api/tokens`) for CI,
scripts, or service accounts. A token **acts as its owner** — it inherits exactly that user's
roles and permissions, no more — and is presented as `Authorization: Bearer agk_…`. The secret
is shown **once** at creation; only a SHA-256 hash is stored. Tokens can carry an expiry and be
**revoked** instantly. You manage your own; no extra permission is needed, since a token can
never do more than you can.

---

## Arabic / RTL localization

The console is **multilingual** (English and العربية out of the box) with a **language toggle**
in the top bar and on the sign-in page. Switching to Arabic flips the whole document to
**right-to-left** — sidebar, layout, and every Angular Material overlay mirror via the CDK BiDi
system — and persists the choice; a browser set to Arabic starts that way.

**The whole catalogue lives in the database**, not in code. The frontend loads the enabled
languages and the active locale's strings from `GET /api/i18n/locales` and `GET /api/i18n/{code}`
(both public — the login page renders one) before first paint, caching them for an instant
subsequent load. So localization is **content, edited at runtime** — no rebuild:

- **Translations** page (needs `i18n.manage`, held by the user administrator): a live editor
  showing every key with its English reference and the target-language value. Saving a string
  takes effect **immediately** for everyone; the editor even re-renders itself if you're editing
  the language you're viewing.
- **Add a language** from that page (code, name, direction). A new locale is pre-filled with the
  English base so the entire UI is covered from day one, then translated key by key. Right-to-left
  languages mirror automatically.
- **Bulk import/export** for translating at scale: **Export CSV** or **Export Excel** downloads
  the whole catalogue as one column per language (`key, en, ar, …`); edit the cells in Excel or
  Sheets, then **Import** the file back. A non-empty cell upserts that `(locale, key)`; blank cells
  are left untouched, so a partial file changes only what it fills in, and unknown locale columns
  are reported and skipped rather than auto-created. The CSV carries a BOM so Excel opens Arabic
  correctly. Every import is a single audited event.
- Enable/disable or set the default language; the default can't be disabled or deleted.

The **approver journey** — sign-in, queue, a build's detail, decisions, statuses — ships
translated into Arabic; the deeper admin screens fall back to their English base text until
someone fills those keys in on the Translations page. Every edit is written to the audit trail.
The seed catalogue lives in `app/i18n_seed.py` and is applied *additively* — new keys appear on
upgrade, but an edited value is never overwritten.

---

## Runtime settings

A **Settings** screen (needs `settings.manage`) exposes a curated set of configuration as
database-backed, audited values that take effect **immediately, without a redeploy** — the
governed alternative to changing environment variables. It covers notification email defaults,
the default SLA target, four-eyes policy approval, re-approval-on-change, the
**password policy** (minimum length; require upper/lower/number/symbol; disallow the username;
block very common passwords — enforced everywhere a local password is set), **sessions &
lockout** (failed-login threshold and lockout duration; session idle timeout and absolute
lifetime), and the **integration config for Email (SMTP) and Active Directory** (see
`app/settings_store.py`). Login/session/integration settings **default to their environment
variable**, so they work from deployment config and can be overridden live. Each integration setting **defaults to its environment variable**, so
it works out of the box from deployment config, and an operator can override any of it in the
UI. **Secret** fields (SMTP / bind passwords) are stored **encrypted** and are write-only — the
API reports only whether one is set, never its value, and a blank field leaves the stored secret
untouched. OIDC / Keycloak stays environment-driven and read-only, because changing the auth
mode or issuer at runtime can't be done safely (a bad value would lock everyone out).

---

## Change-freeze calendars

A **release blackout**: a one-off date range (a code freeze, a public holiday) during which
builds may not be approved, managed at **Change freezes** (`freeze.manage`). Scoped to
environments by a glob; while a freeze is active and matches a build's environment, its
approvals are **paused** with a message naming when they resume. Unlike the weekly
business-hours [window](#approval-time-windows) (snapshotted per run), a freeze is a live
calendar entry — declaring one instantly pauses every matching build in flight. Lift it by
disabling or deleting the entry.

---

## SLA tracking & breach alerts

A policy can set an **SLA target** (hours from intake to a decision), or inherit the global
default from Settings. When a still-pending build passes its target, the scheduler flags it
**breached once** and fires an `sla_breached` alert (email to the active approvers, plus the
webhook/Slack sinks). This is about *visibility* — how long decisions are really taking against
a promise — and is distinct from the **TTL** (which expires the gate) and **escalation** (which
widens the approver audience).

---

## Re-approval on change

If a build is **re-submitted with a changed payload while still pending**, the approvals
collected so far are cleared and its stages re-open — nobody's sign-off silently carries over
to a build that changed under them. Change is detected by a payload hash; an identical
re-submission preserves progress. Governed by the `reapproval.on_change` setting (on by
default); every re-open is audited (`run.rechecked`) and re-notified.

---

## Per-policy callback

Each policy decides **where its decision is reported** (editor → *Callback (gate report)*),
so builds no longer have to carry callback coordinates:

- **From the build** *(default)* — uses the callback the build sent.
- **Azure DevOps** — forces the ADO provider on the build's callback coordinates.
- **Custom URL** — a fully configurable HTTP request: `url`, method, headers, a payload
  template, and **None / Basic (username+password) / Bearer (token)** auth. The
  password/token are stored **encrypted** and never returned or audited — the editor shows
  only whether one is set, and a blank field on re-save keeps the stored secret.

The URL, header values, and payload accept `$`-placeholders substituted with the run's
values at delivery (`$externalKey $status $result $approved $buildId $pipeline $repo
$branch $environment $policyKey $runId $runUrl $triggeredBy`); `$approved` renders as bare
`true`/`false` for clean JSON. The mode and config are **snapshotted onto the run at
intake**, so editing a policy never changes how already-queued builds report back. Custom
requests share the same SSRF guard, `ADO_MOCK` switch, and retry-with-backoff as the
built-in providers — see [pipeline-integration.md](pipeline-integration.md#per-policy-callback-configured-in-the-ui).

---

## Four-eyes policy changes & policy-as-code

Turn on **Require a second admin to approve policy changes** (Settings → Governance) and every
create/edit/delete of a policy becomes a **change request** that a *different* policy
administrator must approve before it takes effect — the author can't approve their own. The
**Policy changes** screen shows each request with a before/after **diff** and Approve/Reject.

Policies are also **portable as code**: **Export** downloads all policies (with their stages) as
JSON, and **Import** re-applies them — add-only, or overwrite existing keys — so a policy set can
be version-controlled and promoted between environments.

---

## Bulk import/export & backup/restore

**Bulk import/export** on the Roles, Groups and Users screens: **Export** downloads all
entries as JSON; **Import** uploads a JSON file and upserts them (merge, or overwrite existing
by key/username). Users import resolves roles/groups by key and can set a password per row (or
a random one the person resets), so onboarding a batch of accounts is one file. Each is guarded
by that entity's own manage permission.

**Backup & restore** (`system.backup`) bundles the whole system — **roles, groups, users,
policies, settings, translations, change freezes** — into one JSON file, with a checkbox per
section on both export and restore, so you can back up everything or just the parts you want,
and move config between environments. Restore applies sections in dependency order (roles →
groups → users → …) and offers **merge** (add/update only) or **replace** (overwrite and prune
to match the file). **Secrets are excluded by default** — SMTP/AD passwords are only in the file
if you tick *Include secrets*, so a backup doesn't casually carry credentials. Every export and
restore is audited.

---

## Notification preferences & per-approver email

Every user has a **My account** page to choose which events reach them **by email** — a master
switch plus per-event toggles (waiting for my approval, decided, escalated, expiring, SLA
breach). When a stage opens, the service emails **the holders of that stage's role** directly
(resolved from membership), honouring each person's preferences; the system defaults live in
Settings → Notifications. Email requires SMTP to be configured.

---

## Account self-service (password)

Local accounts manage their own credentials, no administrator needed:

- **Change password** from **My account** (verifies the current password; enforces the minimum
  length from Settings).
- **Forgot password**: a link on the sign-in page emails a **one-time, 30-minute reset link**
  (only a hash of the token is stored; the response never reveals whether an account exists, so
  it can't enumerate users). Setting a new password via the link logs the account out
  everywhere. Requires SMTP and local accounts; Keycloak identities manage their password in
  Keycloak.

---

## Delegation (out-of-office)

Any signed-in user, at **/delegations**, can hand their approval authority to a colleague
for a time window: *"while I'm on leave, my approvals go to X until Friday."* While active,
the delegate **inherits the delegator's group membership** for seeing and clearing stages —
but votes as **themselves** (one vote per person), with the delegator recorded as
*on behalf of* on the decision and in the audit log. Revoke any time; expired delegations
grant nothing.

---

## Approval time-windows

A policy can restrict *when* its stages may be cleared — e.g. weekdays 09:00–17:00 in a
given timezone (**Approval window** on the policy editor). Outside the window a build simply
**waits**; the window never fails a gate. Admins are exempt so they can act in an emergency.
The window is snapshotted onto the run at intake, so editing the policy never changes an
in-flight build's rules.

---

## Outbound notifications

Beyond the in-app bar, the service can announce events to **a generic webhook, Slack, and
email** (each off unless configured). Events: `created` (a build arrived), `stage_open` (a
stage opened for a group — its members should act), `decided`, `expiring`, and `escalated` (a
stage passed its escalation window). Select which with `NOTIFY_EVENTS`. Every sink is
best-effort and isolated — a failing Slack call never blocks the decision that triggered it.

---

## Slack interactive approvals

When `SLACK_SIGNING_SECRET` and `SLACK_BOT_TOKEN` are set, Slack notifications carry
**Approve / Reject** buttons. A click posts back to `POST /api/integrations/slack/interactions`,
where the service **verifies Slack's request signature** (`v0:timestamp:body` HMAC), maps the
Slack user to an app user by email (`users.info`), and casts the vote through the *same*
eligibility and permission checks as the web UI — the button can never approve something the
person couldn't approve in the console. Without the secrets, notifications are plain text and
the endpoint is inert.

---

## Reliability: retries, expiry, reminders

A single in-process **scheduler** (toggle `SCHEDULER_ENABLED`) handles what the request path
shouldn't:

- **Failed callbacks retry automatically** with exponential backoff up to
  `CALLBACK_MAX_ATTEMPTS`, so a transient Azure DevOps outage self-heals instead of
  stranding a build. After the cap, an admin retries by hand from the run page.
- **Expiry is punctual** — overdue runs flip to `expired` (failing their gate) even when
  nobody is looking at the queue.
- **Reminders** fire once when a pending run is within `REMINDER_BEFORE_HOURS` of its TTL.

Run one scheduler only (single worker, or drive these from cron with `SCHEDULER_ENABLED=false`).

---

## Encryption at rest

The Azure DevOps callback **bearer token is encrypted** (Fernet / AES) in
`approval_runs.callback`, decrypted only in memory at the moment of sending. Set a dedicated
`CALLBACK_ENC_KEY` (a urlsafe-base64 32-byte Fernet key) in production; without one a key is
derived from `SECRET_KEY`. Legacy plaintext rows still work (read-through).

---

## Bulk Keycloak sync

Per-login sync provisions a user when they first sign in. To provision **up front**, a
user administrator can click **Sync from Keycloak** on the Users page. Synced groups
grant nothing until a role is attached to them. It uses the client's
service-account (`client_credentials`) token to pull all groups and users via the
realm-management admin API. The client therefore needs `serviceAccountsEnabled` and the
`view-users` / `query-groups` roles; without them the button reports a clear error and
per-login sync continues to work.

---

## Policy dry-run

**Policies → Dry-run a build** (`/admin/dry-run`) evaluates a hypothetical
pipeline/environment/branch and shows which policy would claim it and the stages it would
get — so you can validate matching rules before a real build hits them. It reads only; it
creates nothing.

---

## Metrics

`GET /metrics` serves Prometheus text (no client library, no auth — scrape from inside):
runs by status, active stages awaiting approval, failed callbacks, active delegations, and a
request-to-approval latency summary. Disable with `METRICS_ENABLED=false`.

---

## Migrations

Schema is managed with **Alembic** ([`migrations/`](../migrations/README.md)). Dev/SQLite
keep `AUTO_CREATE_TABLES=true` for convenience; production sets it `false` and runs
`alembic upgrade head`. See the migrations README for the change workflow and the one-time
`alembic stamp head` when adopting migrations on an existing database.
