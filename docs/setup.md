# Setup

- [Try the demo](#try-the-demo)
- [Start clean](#start-clean)
- [Configure it yourself, step by step](#configure-it-yourself-step-by-step)
- [Without Docker](#without-docker)
- [Resetting](#resetting)

---

## Try the demo

```bash
docker compose up --build
```

| URL | What |
|---|---|
| <http://localhost:8080> | the console (Angular SPA) — sign in locally, or with Keycloak |
| <http://localhost:8080/api/docs> | API reference |
| <http://localhost:8081> | Keycloak admin (`admin` / `admin`) |

Everything is inside the SPA — policies, roles, groups, users, audit, delegations. The left
nav renders from your permissions, so each administrator sees only their own domain.

Demo accounts are listed in [authentication.md](authentication.md#keycloak-in-docker-compose).

### The five-minute tour

1. **Push a build** with the simulator script (stdlib-only, run from the repo):
   ```bash
   python scripts/push_builds.py --token dev-intake-token
   ```
2. Open the **queue**. The build shows *Stage 1/3 · Team lead sign-off*.
3. Sign in as `lead` → approve. It moves to *Stage 2/3 · Security review*.
4. Sign in as `sec1` → approve. **Nothing advances** — that stage needs two approvals.
   Sign in as `sec2` → approve. Stage 3 opens.
5. Sign in as `relmgr` → approve. Every stage is clear, so the gate reports `succeeded`.
6. To watch the callback land, run [`scripts/ado_callback_server.py`](../scripts/ado_callback_server.py)
   and push with `--callback-url` — see [pipeline-integration.md](pipeline-integration.md#the-simulator-scripts).

Rejecting at any stage ends the build immediately: remaining stages are skipped and the
gate fails.

---

## Start clean

The demo data shows the shape of things. To configure a real gate, start empty:

```bash
docker compose -f docker-compose.yml -f docker-compose.clean.yml up --build
```

That overlay changes two things:

- Keycloak imports [`keycloak/realm-minimal.json`](../keycloak/realm-minimal.json) —
  **only** the `approval-gate` client and its group mapper. No groups, no users.
- `SEED_DEMO=false` — **no policies, no users, no builds.** The startup log confirms:
  `SEED_DEMO=false — starting empty (no policies, users or runs)`.

The client and mapper are pre-made deliberately: that part is fiddly plumbing which must be
exactly right, and getting it wrong produces confusing `invalid_scope` or empty-`groups`
failures. Everything representing *your* organisation is left to you. To build the client
by hand too, see
[authentication.md](authentication.md#pointing-at-your-own-keycloak).

---

## Configure it yourself, step by step

### 1. Create your admin group and first admin

At <http://localhost:8081>, sign in `admin` / `admin`, then **switch the realm dropdown
(top-left) from *Keycloak* to *approval-gate*** — everything below is in that realm, and
this is the easiest step to miss.

1. **Groups → Create group** → `user-admin`. (This is `ADMIN_GROUP`; to use another
   name, change that variable and restart.)
2. **Users → Add user** → username, email, name → **Create**.
3. **Credentials → Set password** → *Temporary* **off** → **Save**.
4. **Groups → Join Group** → `user-admin` → **Join**.

### 2. Sign in and confirm

<http://localhost:8080> → *Continue with Keycloak*. You should see **Policies** in the nav.
If not, check `GET /api/me` — it must report `"role": "admin"` and your group. **Nothing
else works until this does.**

### 3. Create your approver groups and people

One group per approval stage you intend — say `release-leads` and `security-review`. Create
each user and join them to their group(s) as above. Someone in **no** group is a read-only
viewer.

### 4. Author your first policy

**Policies → + New policy**, then add stages in order. Field-by-field reference in
[policies.md](policies.md#authoring-a-policy). For example:

| Field | Value |
|---|---|
| Key / Name | `demo-test` / `Demo App Test` |
| Pipeline / Environment / Branch | `*` / `demoTest` / `test` |
| Priority | `10` |

| Stage | Approver group | Min approvals |
|---|---|---|
| Release lead | `release-leads` | 1 |
| Security review | `security-review` | 2 |

### 5. Send a build through

Push a build with `python scripts/push_builds.py`, using an environment and branch your policy matches.
The card should show *Stage 1/2 · Release lead*. Sign in as each approver and clear the
stages — the second will not advance until **both** security reviewers approve. When the
last clears, the callback lands in the simulator's received log.

Once that works, point the real pipeline at `POST /api/checks` and the same policies apply.
See [pipeline-integration.md](pipeline-integration.md).

> **A build pushed before any policy matches is not lost and does not slip through.** With
> the default `NO_POLICY_BEHAVIOR=hold` it gets a single stage requiring `ADMIN_GROUP`,
> labelled *"Unmatched build — admin review"*. Add the right policy and approve it by hand,
> or set `NO_POLICY_BEHAVIOR=reject` to make the pipeline fail loudly instead.

---

## Without Docker

```bash
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8080
```

Defaults: SQLite, `AUTH_MODE=local` with seeded accounts (passwords equal usernames), mock
console on. For an empty local install, bootstrap one admin:

```bash
AUTH_MODE=local SEED_DEMO=false \
BOOTSTRAP_ADMIN_USER=root BOOTSTRAP_ADMIN_PASSWORD='choose-something' \
uvicorn app.main:app --port 8080
```

> `psycopg2-binary` needs a wheel for your Python version. The container uses 3.12; on a
> newer interpreter the install may fail. Tests only need SQLite, so you can omit it
> locally.

---

## Resetting

| Goal | Command |
|---|---|
| Reset the app database only | delete `approvals.db` (SQLite), or drop the Postgres volume |
| Reset everything including Keycloak | `docker compose down -v` |
| Reload an edited realm export | `docker compose down -v && docker compose up` — the import only runs into an **empty** Keycloak database |

Seeding is idempotent: policies, users and demo builds are only created when their tables
are empty, so restarting never duplicates them and never overwrites your edits.
