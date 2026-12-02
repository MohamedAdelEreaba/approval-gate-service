# scripts/ — the pipeline / Azure DevOps simulator

These stand in for the two ends of the Azure DevOps contract so the gate can be
exercised end to end with nothing else present. They live **outside** the service
on purpose: the service ships no build-injection endpoint and no unauthenticated
callback sink (both were removed as a hardening measure). Everything here is
stdlib-only — no dependencies, no install.

| Script | Plays the part of | Does |
|---|---|---|
| [`push_builds.py`](push_builds.py) | the pipeline | POSTs release-preview builds to `POST /api/checks` |
| [`ado_callback_server.py`](ado_callback_server.py) | Azure DevOps | receives the gate's `TaskCompleted` callback |

## Push builds at the gate

```bash
python scripts/push_builds.py --token dev-intake-token
python scripts/push_builds.py --token dev-intake-token \
    --pipeline app-a --environment demoTest --branch test --count 5
```

`--token` is the service's `INTAKE_TOKEN`. Omit it only if the gate runs with an
empty token (dev). Full options: `python scripts/push_builds.py --help`.

## Watch the full round trip

The gate reports its decision back by POSTing to the run's `callback.planUrl`.
Run the receiver, then push builds that point their callback at it:

```bash
# terminal 1 — the fake Azure DevOps
python scripts/ado_callback_server.py --port 9000

# terminal 2 — push a build whose callback comes back to the receiver
python scripts/push_builds.py --token dev-intake-token \
    --callback-url http://localhost:9000 --auth-token cb-secret
```

Approve every stage of that build in the UI. When the last clears, the gate POSTs
`TaskCompleted / succeeded` and it prints in terminal 1. Rejecting prints `failed`.

> If the gate runs in Docker and the receiver on your host, use a callback URL the
> **container** can reach (e.g. `http://host.docker.internal:9000`), and set the
> gate's `ADO_ALLOWED_CALLBACK_HOSTS` to include that host — or leave it empty in
> dev.

## Notes

- `ADO_MOCK=true` on the service is the simpler alternative: it logs the callback
  instead of sending it, so you don't need the receiver at all — but then the
  delivery path isn't actually exercised.
- The service's SSRF guard (`ADO_ALLOWED_CALLBACK_HOSTS`) applies to these
  callbacks too. In dev the allowlist is empty (any host), so the receiver works
  on any port/host.
