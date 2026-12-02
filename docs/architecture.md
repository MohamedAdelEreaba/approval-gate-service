# Architecture

How the service is put together, and why it is shaped this way.

- [The idea](#the-idea)
- [Data model](#data-model)
- [Lifecycle of a build](#lifecycle-of-a-build)
- [State machines](#state-machines)
- [Concurrency and correctness](#concurrency-and-correctness)
- [Module map](#module-map)

---

## The idea

Azure DevOps can gate a deployment behind approvals, but the approver sees only what the
pipeline run page shows them, and the approval rules live in pipeline YAML and environment
configuration. This service moves both halves out:

- **the review** — approvers see the full release preview (services and version bumps,
  work items, PR, commits) in a purpose-built console;
- **the rules** — how many stages, which group clears each, and how many approvals each
  needs are *admin-authored policies* in this service, changed without touching the
  pipeline.

The pipeline states **facts** about a build. The service decides what that build needs.

```
        pipeline                          this service
  ┌──────────────────┐            ┌────────────────────────────┐
  │ "build X, in env │  /api/     │ match a policy             │
  │  Y, from branch  │ ──checks──▶│ expand it into stages      │
  │  Z, here is what │            │ collect approvals in order │
  │  it will deploy" │            │                            │
  └──────────────────┘            └─────────────┬──────────────┘
            ▲                                   │
            └────── TaskCompleted ──────────────┘
                    succeeded | failed
```

The gate is an Azure DevOps **"Invoke REST API" check in async mode**: it calls out, then
waits for a callback. See [pipeline-integration.md](pipeline-integration.md).

---

## Data model

Seven tables. The important structural decisions: the split between **policy** (the rule,
editable) and **run** (one build at the gate, immutable in its shape); and **service-owned
RBAC** — groups and membership are first-class, role is derived.

```
ApprovalPolicy ──1:N──▶ PolicyStage          admin-authored rule
     │                                        "builds matching X need these stages"
     │ (copied at intake, never referenced live)
     ▼
ApprovalRun ────1:N──▶ RunStage ──1:N──▶ Decision
     │                                        one build at the gate
     └── callback {planUrl, planId, …}        + a snapshot of the stages it must clear

User ──1:N──▶ UserRole ◀──N:1── Role         service-owned RBAC
     local or keycloak     assignment          a role carries PERMISSIONS, and is
     (auth_source)         (source: local       what a stage names as its approvers
  │                         or keycloak)
  └──1:N──▶ GroupMember ◀──N:1── Group ──< GroupRole >── Role
                a collection of people; grants only the roles attached to it
```

### `approval_policies` / `policy_stages`

The rule. A policy matches on three glob patterns (`pipeline_pattern`,
`environment_pattern`, `branch_pattern`) and owns an ordered list of stages, each with an
`approver_group` and a `min_approvals` quorum. Full semantics in
[policies.md](policies.md).

| Column | Notes |
|---|---|
| `key` | unique, stable; usable as `policyKey` on the check call |
| `priority` | higher wins when several policies match |
| `enabled` | disabled policies are skipped by matching |
| `requester_cannot_approve` | separation of duties |
| `ttl_hours` | overrides the global `APPROVAL_TTL_HOURS` |

### `approval_runs` / `run_stages` / `decisions`

One run per build at the gate, created by `POST /api/checks` and **idempotent on
`external_key`** — Azure DevOps retries check calls, and a retry must refresh the same row
rather than duplicate the queue entry.

**Stages are a snapshot, not a reference.** At intake the matching policy's stages are
*copied* onto the run. Editing or deleting a policy afterwards cannot retroactively change
what an in-flight build is being approved under, and history stays readable even if the
policy is later renamed or removed (`policy_key` / `policy_name` are also snapshotted).

`decisions` records one vote per person per stage, enforced by a unique constraint on
`(run_stage_id, voter_key)`. `voter_key` is the OIDC subject where available, else
`local:<username>`, so votes survive a display-name change.

The run also carries the Azure DevOps `callback` coordinates and three columns tracking
**delivery separately from the decision**: `callback_state`, `callback_detail`,
`callback_attempts`.

### `users` / `groups` / `user_groups`

Service-owned RBAC. A `User` is `local` (password) or `keycloak` (OIDC subject, refreshed
from claims on login) — `auth_source` records which, and both live in one table. A `Role`
carries a list of **permissions**, and is also what a policy stage names as its approver
pool. A `Group` is a collection of people that hands its attached roles to every member.
`UserRole` and `GroupMember` are the joins, each row tagged with its `source` (`local`
grant or `keycloak` sync). **Capability is derived** — the union of the permissions on
every role a user holds — never stored on the user. A person can carry both Keycloak-synced
and admin-granted membership at once; a re-sync refreshes only the keycloak-sourced set. See
[authentication.md](authentication.md).

---

## Lifecycle of a build

```
 1. POST /api/checks  (X-Gate-Token)
        │
        ├─ externalKey already present and decided?  → return unchanged, do nothing
        ├─ externalKey already present and open?     → refresh detail, keep progress
        │
        └─ new: match a policy on (pipeline, environment, branch)
                 │
                 ├─ matched      → copy its stages onto the run
                 ├─ no match     → NO_POLICY_BEHAVIOR: hold | auto_approve | reject
                 │
                 └─ activate stage 1  (or finish immediately if there are no stages)

 2. approvers vote on the ACTIVE stage only
        │
        ├─ approve, quorum not yet met  → record the vote, stage stays active
        ├─ approve, quorum met          → stage approved, next stage activated
        ├─ approve, no next stage       → run approved      ─┐
        └─ reject (any stage)           → stage rejected,    │
                                          remaining skipped, │
                                          run rejected      ─┤
                                                             │
 3. run leaves `pending` exactly once ───────────────────────┘
        │
        └─ POST TaskCompleted {succeeded|failed} to the callback coordinates
             │
             ├─ delivered → callback_state = sent (or mocked)
             └─ failed    → callback_state = failed; the DECISION still stands,
                            and an admin can retry delivery
```

Expiry and admin cancellation enter at step 3 with `failed`.

---

## State machines

**Run** (`approval_runs.status`)

| From | To | Trigger |
|---|---|---|
| — | `pending` | intake created the run |
| `pending` | `approved` | the last stage reached its quorum |
| `pending` | `rejected` | anyone rejected, at any stage |
| `pending` | `expired` | `expires_at` passed; detected on a read path |
| `pending` | `canceled` | admin override |

`approved` sends `succeeded`; every other terminal state sends `failed`. Terminal states
are final — there is no reopening.

**Stage** (`run_stages.status`)

| From | To | Trigger |
|---|---|---|
| — | `waiting` | created at intake |
| `waiting` | `active` | the previous stage cleared (stage 1: at intake) |
| `active` | `approved` | `min_approvals` approve votes recorded |
| `active` | `rejected` | one reject vote |
| `waiting` | `skipped` | the run ended before this stage was reached |

**Callback delivery** (`approval_runs.callback_state`)

| Value | Meaning |
|---|---|
| `none` | nothing sent — the run is still open, or it carried no callback coordinates |
| `sent` | Azure DevOps accepted the event |
| `mocked` | `ADO_MOCK=true`; the call was logged, not made |
| `failed` | delivery failed; retryable by an admin |

---

## Concurrency and correctness

Three specific hazards, and what handles each:

**Two approvers clearing the final stage at the same instant.** The transition out of
`pending` is a guarded UPDATE — `UPDATE … SET status=? WHERE id=? AND status='pending'` —
and only the caller whose `rowcount` is 1 sends the callback. Azure DevOps therefore hears
about a run exactly once.

**The same person voting twice.** A unique constraint on `(run_stage_id, voter_key)`. The
double-click case surfaces as an `IntegrityError`, caught and reported as "You have
already voted on this stage."

**A decision we could not transmit.** Deliberately *not* treated as "undecided". The
decision is a fact about people; delivery is a separate concern with its own state. So the
run is marked decided, `callback_state` records the failure, and the run page offers a
retry to admins. The alternative — refusing to record the vote — would silently discard
human decisions whenever Azure DevOps was briefly unreachable.

**Assumption:** one worker process. `Dockerfile` runs a single uvicorn worker. The
completion transition and double-vote guard are safe across processes, but FIFO ordering
has not been tested under concurrency — see [operations.md](operations.md#scaling).

---

## Module map

```
app/
  main.py         app factory, lifespan (create tables + seed), middleware, routers
  config.py       every setting, read from the environment at import time
  db.py           engine / session / Base; SQLite foreign-key pragma
  util.py         naive-UTC clock, group-name normalization
  models.py       the seven tables and their derived helpers

  policy.py       matching (globs, priority, specificity) + flattening to stage specs
  service.py      the state machine: intake, quorum, stage advance, completion, expiry
  ado.py          the TaskCompleted callback to Azure DevOps
  rbac.py         groups, membership, Keycloak → service group sync
  security.py     auth seam: hashing, claims → User, current_user / require_admin
  oidc.py         Keycloak handshake: discovery, code exchange, ID-token verification

  permissions.py  the permission catalogue + the built-in roles
  api.py          JSON API — intake, queue, decisions, sign-in
  api_admin.py    JSON API — policies, roles, groups, users, audit, delegations, metrics
  headers.py      security response headers
  web.py          the redirect-based auth endpoints (OIDC flow + logout)
  spa.py          backend placeholder / optional all-in-one SPA serving

frontend/         the Angular console — its OWN service (nginx + the built bundle)
  nginx.conf             serves the SPA, reverse-proxies /api /auth /logout to the backend
  Dockerfile             node build → nginx

scripts/          standalone pipeline / Azure DevOps simulator (not part of the service)
  push_builds.py         POSTs builds to /api/checks
  ado_callback_server.py receives the TaskCompleted callback
```

**Two deployables.** The backend above speaks only JSON (plus the OIDC redirects);
the console is a separate nginx service that serves the SPA and proxies the API
paths to the backend, which is not published outside the internal network. One
public origin keeps the session cookie same-site — see
[frontend.md](frontend.md#two-services).

**Layering rule:** route handlers stay thin. Every state transition lives in `service.py`,
every matching decision in `policy.py`. `security.current_user` is the single seam between
authentication modes — swapping identity providers touches that file and `oidc.py`, nothing
else.
