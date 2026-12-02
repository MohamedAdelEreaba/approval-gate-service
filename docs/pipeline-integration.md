# Pipeline integration

How the gate connects to Azure DevOps — and how the whole loop is exercised without it.

- [The contract](#the-contract)
- [Wiring the pipeline](#wiring-the-pipeline)
- [The simulator scripts](#the-simulator-scripts)
- [Testing with curl](#testing-with-curl)
- [Rollout](#rollout)

---

## The contract

The gate is an Azure DevOps **"Invoke REST API" check in asynchronous mode** on the
approval environment. Azure DevOps calls out with the build detail plus plan coordinates,
then waits. This service stores the request, runs it through its stages, and — **once, when
the run ends** — posts a `TaskCompleted` event back.

```
Azure DevOps                          this service
     │
     │  POST /api/checks
     │  X-Gate-Token: <INTAKE_TOKEN>
     │  { build detail, payload, callback }
     ├─────────────────────────────────────────▶  match policy → stages → queue
     │                                                     │
     │   (waits — no build agent is held)                  │  approvers clear
     │                                                     │  the stages in order
     │  POST {planUrl}/{projectId}/_apis/                  │
     │       distributedtask/hubs/{hubName}/               │
     │       plans/{planId}/events                         │
     │  { "name":"TaskCompleted", "result":"succeeded" }   │
     ◀─────────────────────────────────────────────────────┘
     │
     └─ gate passes (succeeded) or fails (failed)
```

**Request** — full field reference in [api.md](api.md#post-apichecks). The essentials:

- `externalKey` — the idempotency key, conventionally `planId:jobId:taskInstanceId`.
  Azure DevOps retries check calls; a retry must refresh the same run, not duplicate it.
- `pipeline`, `environment`, `branch` — the facts a policy matches on.
- `payload` — the release preview shown to approvers.
- `callback` — `planUrl`, `projectId`, `hubName`, `planId`, `jobId`, `taskInstanceId`,
  `authToken`.

**Callback**

```
POST {planUrl}/{projectId}/_apis/distributedtask/hubs/{hubName}/plans/{planId}/events
     ?api-version=2.0-preview.1
Authorization: Bearer {authToken}
Content-Type: application/json

{ "name": "TaskCompleted", "taskId": "{taskInstanceId}", "jobId": "{jobId}",
  "result": "succeeded" | "failed" }
```

`approved` → `succeeded`. `rejected`, `expired` and `canceled` → `failed`.

**One callback per run**, not per stage. If the callback coordinates are missing fields the
run still completes and records why nothing was sent.

## CI gate providers

The run lifecycle is CI-agnostic; only the callback above is Azure DevOps-specific. A build
chooses how its decision is reported back with **`callback.provider`** (or the
`DEFAULT_GATE_PROVIDER` setting when it's omitted). Existing Azure DevOps payloads need no
change — a callback carrying `planUrl` is recognised as `azure_devops` automatically.

| Provider | `callback` shape | What the service does when the run finishes |
|---|---|---|
| `azure_devops` *(default)* | `planUrl, projectId, hubName, planId, jobId, taskInstanceId, authToken` | POSTs the `TaskCompleted` event above. |
| `webhook` | `url, authToken` (optional), `externalKey` | POSTs a small stable body to `url` — any CI can gate on it. |

The **webhook** body:

```
POST {url}
Authorization: Bearer {authToken}      # only if authToken is set
Content-Type: application/json

{ "event": "approval.decision", "externalKey": "…",
  "status": "approved" | "rejected", "approved": true | false }
```

Both providers share the same SSRF guard (`ADO_ALLOWED_CALLBACK_HOSTS`, http/https only), the
same at-rest encryption of `authToken`, the same automatic retry-with-backoff, and the same
`ADO_MOCK` switch. So a GitHub Actions job, for example, sends its build with
`callback: {"provider":"webhook","url":"https://…/gate","authToken":"…","externalKey":"…"}`
and blocks on that URL until the decision arrives — no Azure DevOps involved.

### Per-policy callback (configured in the UI)

The build no longer has to carry callback coordinates at all. A policy can own the
callback so **every run it matches** reports to the same destination, chosen in the
policy editor under **Callback (gate report)**:

| Mode | Where the decision goes |
|---|---|
| **From the build** *(default)* | Uses the `callback` the build sent — the behaviour above. |
| **Azure DevOps** | Forces the `azure_devops` provider on the build's callback coordinates. |
| **Custom URL** | Sends a fully configurable HTTP request the policy defines. |

For **Custom URL** the policy sets the `url`, HTTP `method`, `headers`, a `payload`
template, and authentication — **None**, **Basic** (username + password), or **Bearer**
(token). The password/token are stored **encrypted** (Fernet) and are never returned by
the API or written to the audit log; the editor shows only whether one is set, and
leaving the field blank on a re-save keeps the stored value.

Any of `url`, header values, and the payload may contain `$`-placeholders that are
substituted with the run's values at delivery time:

```
$externalKey  $status   $result   $approved   $buildId    $pipeline   $repo
$branch       $environment         $policyKey  $runId      $runUrl     $triggeredBy
```

`$approved` renders as bare `true`/`false` so it drops straight into JSON, e.g.:

```jsonc
// URL:     https://ci.example/gate/$environment
// Header:  X-Env: $environment
// Payload: {"key":"$externalKey","result":"$result","approved":$approved}
```

The custom request shares the same SSRF guard, `ADO_MOCK` switch, and retry-with-backoff
as the built-in providers. The chosen mode and config are **snapshotted onto the run** at
intake, so editing a policy never changes how already-queued builds report back.

### What the payload should contain

`payload` is exactly the shape the pipeline's `release_preview.py` already produces, so
wiring it up is mostly forwarding that JSON:

```jsonc
{
  "services":  [ { "name": "auth-api", "buildtype": "MINOR",
                   "current": "1.4.2-beta.7", "next": "1.5.0-beta.0",
                   "image": "auth-api", "path": "services/auth-api" } ],
  "workItems": [ { "id": "4821", "title": "Refresh-token rotation",
                   "type": "User Story", "state": "Done", "url": "…" } ],
  "pr":        { "id": "312", "title": "…", "url": "…",
                 "createdBy": "…", "completedBy": "…", "description": "markdown" },
  "commits":   [ { "id": "a1b2c3d4", "shortId": "a1b2c3d",
                   "message": "feat(auth): rotate refresh tokens", "author": "Dev One" } ]
}
```

It is stored and rendered as-is. Extra keys are ignored; missing sections render as
"No work items linked" and similar. `services[].buildtype` colours the version-bump pill
(`MAJOR` / `MINOR` / `PATCH`); a `current` of `0.0.0` is badged **NEW**.

---

## Wiring the pipeline

The pipeline sends **no approval rules** — only facts. Number of stages, approver groups
and quorums come from the matching policy, so changing the flow is an admin action here,
not a pipeline commit.

Checklist:

1. Create an **Invoke REST API** check on the approval environment, in **asynchronous**
   (callback) mode, with a generous timeout — the service has its own
   `APPROVAL_TTL_HOURS` and will report `failed` on expiry.
2. Point it at `POST https://<gate>/api/checks` with header `X-Gate-Token`.
3. Send the body above, including the plan coordinates Azure DevOps exposes to the check.
4. Create matching **policies** in `/admin` for the environments and branches you gate. If
   nothing matches, `NO_POLICY_BEHAVIOR` decides what happens — the default holds the build
   for an admin rather than passing it.
5. Confirm the round trip on a throwaway build before relying on it.

> **The gate cannot be safer than its policy.** A policy with no stages, or one whose stage
> names a group that does not exist, either passes everything or blocks everything. See
> [policies.md](policies.md#watch-for-a-stage-naming-a-group-nobodys-in).

---

## The simulator scripts

Both ends of the contract are simulated by two **standalone scripts** in
[`scripts/`](../scripts/) — stdlib-only, run against a live gate. They live **outside** the
service on purpose: the service ships no build-injection endpoint and no callback sink, so
there is nothing extra to disable in production. Your existing pipeline is never modified.

| Script | Plays | What it does |
|---|---|---|
| [`push_builds.py`](../scripts/push_builds.py) | the pipeline | builds a realistic release payload and sends a genuine `POST /api/checks`, with the real `X-Gate-Token`. The intake path is not stubbed. |
| [`ado_callback_server.py`](../scripts/ado_callback_server.py) | Azure DevOps | a tiny HTTP server implementing the plan-events endpoint; prints each `TaskCompleted` it receives. |

Full round trip:

```bash
# terminal 1 — the fake Azure DevOps
python scripts/ado_callback_server.py --port 9000

# terminal 2 — push a build whose callback comes back to the receiver
python scripts/push_builds.py --token dev-intake-token \
    --callback-url http://localhost:9000 --auth-token cb-secret
```

Approve every stage in the UI; when the last clears, the gate makes a **real HTTP callback**
to the receiver, which prints `TaskCompleted / succeeded`. With `ADO_MOCK=false` (the
default) the delivery path is exercised, not faked. `ADO_MOCK=true` is the blunter
alternative — it logs the callback instead of sending it and marks `callback_state` as
`mocked`, so you don't need the receiver at all.

> If the gate runs in Docker and the receiver on your host, point `--callback-url` at a host
> the container can reach (e.g. `http://host.docker.internal:9000`) and include that host in
> `ADO_ALLOWED_CALLBACK_HOSTS` (or leave the allowlist empty in dev).

---

## Testing with curl

**Push a build** — works against any stack, needs only the token:

```bash
curl -s -X POST http://localhost:8080/api/checks \
  -H 'Content-Type: application/json' \
  -H 'X-Gate-Token: dev-intake-token' \
  -d '{"externalKey":"curl-'"$(date +%s)"':job-1:task-1",
       "pipeline":"app-a","buildId":"9001","branch":"test",
       "environment":"demoTest","triggeredBy":"Curl Tester",
       "payload":{"services":[],"workItems":[],"pr":{},"commits":[]},
       "callback":{}}'
```

> Use a **unique `externalKey`** each time. It is the idempotency key, so re-sending the
> same one refreshes that build instead of creating a new one — and nothing new is
> announced, which looks like a broken notification when it is not.

**Read the queue and notifications** — these need a session. In **local mode** that is a
JSON login, so the whole loop is curl-able:

```bash
curl -s -c /tmp/gate.jar -X POST http://localhost:8080/api/login \
     -H 'Content-Type: application/json' \
     -d '{"username":"lead","password":"lead"}'

curl -s -b /tmp/gate.jar 'http://localhost:8080/api/notifications'
#   {"latest":5,"new":0,"forYou":0,"items":[]}      ← establishes the marker

# …push a build or two…

curl -s -b /tmp/gate.jar 'http://localhost:8080/api/notifications?since=5'
#   {"latest":7,"new":2,"forYou":2,"items":[…]}

curl -s -b /tmp/gate.jar 'http://localhost:8080/api/runs?status=pending&pageSize=2'
```

Against the **Keycloak** stack these return `401`, and driving the OIDC login from curl is
impractical: Keycloak issues `AUTH_SESSION_ID` as `Secure`, and curl — unlike a browser on
`localhost` — will not send it back over plain HTTP. Push builds with curl and watch the
UI, or run a local-mode instance for scripted checks.

**Approve** (local mode, continuing the session above):

```bash
curl -s -b /tmp/gate.jar -X POST http://localhost:8080/api/runs/7/approve \
     -H 'Content-Type: application/json' -d '{"note":"looks right"}'
```

---

## Rollout

- **Keep the native Azure DevOps *Approvals* check alongside this during rollout**, so an
  outage here cannot block deploys. Remove it once you trust the gate.
- Start with a **non-production environment** and a policy that mirrors your existing
  approver groups.
- Watch `callback_state` on the first real builds. `failed` means the decision was recorded
  but Azure DevOps was not told — see [operations.md](operations.md#callback-delivery).
- The callback `authToken` is stored **in plaintext** in `approval_runs.callback`. Encrypt
  at rest before production, or accept that anyone with database access can complete a gate.
