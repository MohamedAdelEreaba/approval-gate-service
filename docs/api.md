# API reference

Interactive docs are served at **`/api/docs`** (OpenAPI at `/api/openapi.json`).

- [Authentication](#authentication)
- [Intake](#intake)
- [Runs](#runs)
- [Decisions](#decisions)
- [Notifications](#notifications)
- [Introspection](#introspection)
- [Health](#health)
- [Administration](#administration-json)
- [Non-API routes](#non-api-routes)
- [Errors](#errors)

---

## Authentication

Two audiences, two schemes. **Nothing is anonymous** except `/healthz` — an approval queue
carries PR descriptions, work items and commit messages.

| Caller | Scheme |
|---|---|
| the pipeline | `X-Gate-Token: <INTAKE_TOKEN>` header, on `POST /api/checks` only |
| people and tools | session cookie from `POST /api/login` (local) or the OIDC flow |

The Angular SPA is served from the **same origin**, so it authenticates with exactly this
cookie — there is no token in the browser. There is **no bearer-token API auth** for the
session endpoints: a Keycloak access token will not authenticate them.

| Endpoint | Requires |
|---|---|
| `POST /api/checks` | `X-Gate-Token` (skipped if `INTAKE_TOKEN` is empty) |
| `GET /api/auth/config` | nothing — tells the SPA which sign-in methods to offer |
| `POST /api/login`, `POST /api/logout` | nothing / session |
| `GET /api/runs`, `GET /api/runs/{id}`, `GET /api/runs/{id}/eligibility` | session |
| `POST /api/runs/{id}/approve\|reject` | session |
| `GET /api/notifications`, `GET /api/me`, `GET\|POST\|DELETE /api/delegations` | session |
| `POST /api/runs/{id}/cancel` | `run.cancel` |
| `POST /api/runs/{id}/callback/retry` | `run.callback.retry`, or `run.callback.retry.own` on a run you approve |
| `/api/policies…` (list paginated, `?q=&page=&pageSize=`; incl. stages and dry-run) | `policy.manage` |
| `GET /api/roles` (paginated, `?q=&page=&pageSize=`) | `role.manage`, `policy.manage` **or** `user.manage` |
| `POST\|PUT\|DELETE /api/roles…` | `role.manage` |
| `GET /api/groups` (paginated, `?q=&page=&pageSize=`) | `group.manage` **or** `user.manage` |
| `POST\|PUT\|DELETE /api/groups…` | `group.manage` |
| all `/api/users…`, `/api/keycloak/sync` | `user.manage` |
| `GET /api/audit`, `GET /api/audit.csv` | `audit.view` |
| `GET /api/metrics/summary` | `dashboard.view` |
| `GET /api/permissions` | any signed-in user |

Guards check a **permission**, never a role name — see
[authentication.md](authentication.md#roles-permissions-and-groups). `GET /api/me` returns
the caller's full permission list, which is what the console renders its nav and its action
buttons from.

---

## Sign-in

### `GET /api/auth/config`

Unauthenticated. Tells the SPA which sign-in methods to render — local-first, with the
Keycloak button appearing only when OIDC is configured.

```json
{ "localEnabled": true, "keycloakEnabled": false, "authMode": "local",
  "seedDemo": true, "keycloakLoginUrl": null,
  "environments": ["demoDev", "demoTest"], "queueMode": "parallel" }
```

### `POST /api/login`

Local username/password sign-in. Sets the session cookie and returns the same body as
`GET /api/me`. `400` if local login is disabled, `401` on bad credentials (the response is
deliberately identical for an unknown user and a wrong password).

```bash
curl -s -c jar -X POST http://localhost:8080/api/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"lead","password":"lead"}'
```

For Keycloak, send the browser to `GET /auth/login` instead — it is a redirect flow, not a
JSON endpoint.

### `POST /api/logout`

Clears the session cookie. `{ "ok": true }`. To also end the Keycloak SSO session, send the
browser to `GET /logout`.

---

## Intake

### `POST /api/checks`

Register a build at the gate. Called by the pipeline. **Idempotent on `externalKey`.**

Headers: `Content-Type: application/json`, `X-Gate-Token: <INTAKE_TOKEN>`

```jsonc
{
  "externalKey": "planId:jobId:taskInstanceId",  // REQUIRED, non-empty; the idempotency key
  "pipeline": "app-a",
  "repo": "ORG/app-a",
  "buildId": "2001",
  "runUrl": "https://.../_build/results?buildId=2001",
  "branch": "test",
  "environment": "demoTest",
  "triggeredBy": "Dev One",
  "triggeredByEmail": "dev.one@example.com",     // used for separation of duties
  "policyKey": "",                               // optional: pin a policy, skipping matching
  "payload": {                                   // the release preview, shown to approvers
    "services":  [ { "name","buildtype","current","next","image","path" } ],
    "workItems": [ { "id","title","type","state","url" } ],
    "pr":        { "id","title","url","createdBy","completedBy","description" },
    "commits":   [ { "id","shortId","message","author" } ]
  },
  "callback": {                                  // Azure DevOps async-check coordinates
    "planUrl","projectId","hubName","planId","taskInstanceId","jobId","authToken"
  }
}
```

Every field except `externalKey` is optional. `payload` is passed through untouched and only
ever rendered, so extra keys are harmless.

**200** — the run, and the stages it was assigned:

```json
{ "id": 7, "externalKey": "plan-2001:job-1:task-1", "status": "pending",
  "policy": "Demo App — Test (3 stages)",
  "stages": [
    { "order": 1, "name": "Team lead sign-off", "role": "demo-approvers-teamlead",
      "minApprovals": 1, "status": "active" },
    { "order": 2, "name": "Security review", "role": "demo-approvers-security",
      "minApprovals": 2, "status": "waiting" } ] }
```

**Repeat calls with the same `externalKey`:**

| Run state | Effect |
|---|---|
| open (`pending`) | build detail, payload and callback are refreshed; **stages and votes are untouched** |
| decided | returned unchanged; a decided gate is never reopened |

**401** invalid or missing `X-Gate-Token` · **409** `NO_POLICY_BEHAVIOR=reject` and nothing
matched · **422** `externalKey` missing or empty

---

## Runs

### `GET /api/runs`

Paginated queue. Session required.

| Param | Default | Notes |
|---|---|---|
| `status` | `pending` | `pending`, `approved`, `rejected`, `expired`, `canceled`, or `all` |
| `environment` | *(all)* | exact match |
| `page` | `1` | clamped into range — out-of-range never errors |
| `pageSize` | `QUEUE_PAGE_SIZE` (12) | capped at 200 |

Calling this also runs TTL housekeeping, so overdue runs flip to `expired`.

```json
{ "items": [ … ], "page": 2, "pages": 4, "pageSize": 25, "total": 87 }
```

Each item:

```json
{ "id": 7, "externalKey": "…", "pipeline": "app-a", "repo": "ORG/app-a",
  "buildId": "2001", "runUrl": "…", "branch": "test",
  "environment": "demoTest", "triggeredBy": "Dev One",
  "status": "pending", "policy": "Demo App — Test", "policyKey": "demo-test",
  "stagesCleared": 1, "stagesTotal": 3,
  "currentStage": "Security review", "currentStageRole": "demo-approvers-security",
  "approvalsOutstanding": 1,
  "requestedAt": "…", "expiresAt": "…", "completedAt": null,
  "queuePosition": 1, "actionable": true,
  "callbackState": "none", "callbackDetail": "" }
```

`queuePosition` is the 1-based position among pending runs **in the same environment**
(oldest first); it only constrains anything in `fifo` mode. `actionable` is whether the
queue permits action now — not whether *you* may act, which is per stage.

### `GET /api/runs/{id}`

One run, with the full stage timeline and release payload. Session required.

Adds to the above:

```json
{ "stages": [
    { "order": 1, "name": "Team lead sign-off", "role": "demo-approvers-teamlead",
      "minApprovals": 1, "status": "approved", "instructions": "…",
      "approvals": [ { "by": "Team Lead", "note": "looks right", "at": "…" } ] } ],
  "payload": { "services": [ … ], "workItems": [ … ], "pr": { … }, "commits": [ … ] } }
```

> `approvals` lists **all** decisions recorded against the stage, including a rejection.

**404** unknown id

---

## Decisions

### `POST /api/runs/{id}/approve` · `POST /api/runs/{id}/reject`

Vote on the run's currently active stage. Session required.

```json
{ "note": "optional free text" }
```

**200**

```json
{ "ok": true, "status": "pending",
  "message": "“Security review” still needs 1 more.",
  "run": { … full detail … } }
```

`status` is the **run's** status — still `pending` while stages remain. Approving does not
mean the build is approved; check `status` for that.

**400** action is not `approve` or `reject` · **404** unknown id · **409** the vote was
refused — `detail` explains why, in words meant for the approver:

- `This build is already approved.`
- `“Team lead sign-off” is cleared by the demo-approvers-teamlead group, which you are not in.`
- `You triggered this build, so you cannot approve it.`
- `You have already voted on this stage.`
- `Queued behind 2 other build(s) in demoTest (FIFO mode).`

### `POST /api/runs/{id}/cancel` — admin

Abandon a pending run and fail its gate. Remaining stages become `skipped`.

```json
{ "note": "release window closed" }
```

**200** `{ "ok": true, "status": "canceled", "message": "Canceled. reported 'failed' …" }`
**403** not an admin · **409** the run is not pending

### `POST /api/runs/{id}/callback/retry` — admin

Re-send the TaskCompleted event for a finished run whose delivery failed. No body.

```json
{ "ok": true, "callbackState": "sent", "detail": "reported 'succeeded' to Azure DevOps" }
```

The decision itself is never changed — this only retransmits. See
[operations.md](operations.md#callback-delivery).

---

## Notifications

### `GET /api/notifications`

New pending builds since a marker. Drives the UI's notification bar. Session required.

| Param | Default | Notes |
|---|---|---|
| `since` | `-1` | the highest run id you have already seen |

**Omitting `since`, or any negative value, establishes the marker** and reports nothing
new — so a fresh page never opens announcing builds already on screen.

> **Zero is a real marker, not "no marker".** Someone watching an empty queue holds a
> marker of `0` and must still be told about the first build that arrives.

```json
{ "latest": 42, "new": 3, "forYou": 1,
  "items": [ { "id": 42, "pipeline": "app-a", "buildId": "2001",
               "environment": "demoTest", "branch": "test",
               "stage": "Security review", "group": "demo-approvers-security",
               "forYou": false } ] }
```

`forYou` (both the count and the per-item flag) is whether **the caller** can act on it
right now. `items` is capped at 20; `new` is the count of those returned.

Only `pending` runs appear — a build decided since your marker drops out of the feed.

---

## Introspection

### `GET /api/me`

Who the service thinks you are. The fastest way to debug an approval refusal.

```json
{ "username": "sec1", "displayName": "Security One", "email": "sec1@example.com",
  "role": "approver", "groups": ["demo-approvers-security"] }
```

### `GET /api/runs/{id}/eligibility`

Whether you may act on a run, and if not, why — the same wording the UI shows.

```json
{ "allowed": false, "reason": "“Team lead sign-off” is cleared by the …", "stage": "Team lead sign-off" }
```

---

## Health

### `GET /healthz`

Unauthenticated. `{ "status": "ok", "auth": "keycloak" }`

---

## Administration (JSON)

These back the SPA's admin screens. All take and return JSON; all need a session, and the
role shown in [Authentication](#authentication).

| Route | Notes |
|---|---|
| `GET /api/policies` | `{ items, environments }`, each policy with its stages |
| `GET /api/policies/dry-run?pipeline=&environment=&branch=` | which policy *would* match |
| `POST\|PUT\|DELETE /api/policies[/{id}]` | policy CRUD; the key is slugified from the name |
| `POST /api/policies/{id}/stages` · `PUT\|DELETE .../stages/{sid}` | stage CRUD |
| `POST /api/policies/{id}/stages/{sid}/move` | `{ "direction": "up"\|"down" }` |
| `GET /api/permissions` | the catalogue the role editor renders |
| `GET /api/roles`, `GET /api/roles/{id}` | roles; the detail lists holders and how they got it. The list is paginated and filterable (`q`, `page`, `pageSize`, max 200) |
| `POST\|PUT\|DELETE /api/roles[/{id}]` | role CRUD. Unknown permissions are dropped; built-in roles and roles named by a stage cannot be deleted |
| `GET /api/groups`, `GET /api/groups/{id}` | catalogue; the detail includes members. The list is paginated and filterable |
| `POST\|PUT\|DELETE /api/groups[/{id}]` | group CRUD; `roleIds` sets what the group grants |
| `GET /api/users?q=&page=&pageSize=` | paginated `{ items, page, pages, total }` |
| `POST\|PUT\|DELETE /api/users[/{id}]` | user CRUD (local accounts) |
| `POST /api/users/{id}/password` | set a local password |
| `POST /api/users/{id}/roles` · `DELETE .../roles/{rid}` | assign/revoke a role directly |
| `POST /api/users/{id}/groups` · `DELETE .../groups/{gid}` | group membership |
| `POST /api/users/{id}/logout-everywhere` | bump the user's session epoch — kills live sessions |
| `POST /api/keycloak/sync` | bulk-import groups and users from Keycloak |
| `GET /api/audit?action=&target=&page=` | paginated audit trail |
| `GET /api/audit.csv?action=&target=` | the same, as a CSV download |
| `GET /api/metrics/summary` | counts by status, open stages, failed callbacks, avg time |
| `GET\|POST /api/delegations` · `DELETE /api/delegations/{id}` | your own out-of-office cover |

Guard rails are enforced server-side, not just in the UI: no change may leave the install
with nobody holding `user.manage`, built-in roles cannot be deleted, a role named by a
policy stage cannot be deleted, and you cannot delete or deactivate your own account.

---

## Non-API routes

The Angular SPA owns `/` and every path that is not reserved below; a deep link like
`/runs/7` returns the app shell so a refresh works. The server-rendered console that used
to live at `/legacy` has been **removed** — the SPA reached parity and replaced it.

| Route | Notes |
|---|---|
| `GET /` and any unreserved path | the SPA shell (`index.html`) |
| *reserved:* `/api`, `/auth`, `/healthz`, `/metrics`, `/docs` | never served the shell — a stray path here is a 404 |
| `GET /auth/login`, `GET /auth/callback` | the Keycloak redirect flow |
| `GET /logout` | full sign-out, including the Keycloak SSO session |

There are **no** mock/simulator routes on the service — the pipeline and Azure DevOps
simulators are standalone scripts ([`scripts/`](../scripts/)) that call the API from outside.

Browser sessions are protected against cross-site POSTs by a `SameSite=lax` session cookie.

---

## Errors

FastAPI's standard shape: `{"detail": "…"}`.

| Code | Meaning |
|---|---|
| `400` | malformed action |
| `401` | not signed in, or bad `X-Gate-Token` |
| `403` | signed in, but not an admin |
| `404` | unknown run or policy |
| `409` | a rule refused it — vote not permitted, or intake rejected. `detail` is human-readable |
| `422` | request body failed validation |

`409` is the interesting one: it means the request was well-formed and you were
authenticated, but a **domain rule** said no. Show `detail` to the user verbatim.
