# Authentication, users, roles and permissions

The service **owns its RBAC**: users, groups and role are managed inside the service
(the console's **Users**, **Groups** and **Roles** pages). Keycloak is an optional authentication provider that
can *feed* group membership on login; local username/password accounts work alongside it.

- [Three modes](#three-modes)
- [Groups, membership and roles](#groups-membership-and-roles)
- [Managing users and groups in the service](#managing-users-and-groups-in-the-service)
- [Keycloak group sync](#keycloak-group-sync)
- [Keycloak in docker-compose](#keycloak-in-docker-compose)
- [Pointing at your own Keycloak](#pointing-at-your-own-keycloak)
- [Editing the realm export](#editing-the-realm-export)
- [Local mode](#local-mode)
- [Troubleshooting](#troubleshooting)

---

## Three modes

`AUTH_MODE` decides which sign-in methods are offered. Whichever signs a session in, the
rest of the app reads the same `User`, whose groups and role come from the service's own
tables. `security.current_user` is the single seam.

| Mode | Sign-in methods | Use for |
|---|---|---|
| `hybrid` | **both** — Keycloak *and* local accounts | production with SSO plus a break-glass admin |
| `keycloak` | OIDC only | SSO-only production |
| `local` | username/password only | bare `uvicorn`, tests, no-dependency demos |

In `hybrid` the login page shows the Keycloak button and the local form. A user row is
either `local` (has a password) or `keycloak` (has an OIDC subject); both live in one
`users` table. A session records its origin, and is rejected if the current mode no longer
permits that origin.

### The OIDC flow

```
/auth/login   → state + nonce into the session, redirect to Keycloak's authorize endpoint
              ← user signs in
/auth/callback → verify state, exchange the code (back channel),
                 verify the ID token: signature (JWKS), issuer, audience, expiry, nonce
                 → upsert the User, sync its groups, start the session
/logout        → clear the session, then RP-initiated logout at Keycloak
```

The ID token is verified rather than trusted: signature against the realm's JWKS, `aud`
must contain the client id, `exp` must be in the future, `nonce` must match.

### Sessions

The session is a **stateless signed cookie** (signed with `SECRET_KEY`), so it survives
restarts and redeploys — nothing is stored server-side. It carries the user's **stable
identity** (OIDC subject or `local:<username>`), not just a row id, and is honored only
while every binding still holds: the user exists and is active, the identity still matches,
the origin is permitted by the current `AUTH_MODE`, and neither the **per-user** nor the
**global** session epoch has advanced.

A session ends when:

- the user **signs out**, or the cookie's `SESSION_MAX_AGE` (8 h) elapses; or
- an admin uses **Sign out everywhere** on the user page, or **deactivates** them (both bump
  the user's epoch, killing existing cookies immediately — so a later reactivation can't
  resurrect an old one); or
- `SESSION_EPOCH` is bumped (logs *everyone* out); or
- `SECRET_KEY` changes (invalidates every signature).

> Because the identity binding is by subject/username, a database **reseed that reassigns
> row ids** (e.g. `docker compose down -v`) invalidates stale cookies rather than silently
> mapping them onto a different user — you're prompted to sign in again.

---

## Roles, permissions and groups

Authorization has exactly one currency: a **permission**. Every guard in the service
asks the same question — *does this user hold this permission?* — and nothing anywhere
checks a role's *name*.

**A role is a named bundle of permissions** (`roles` table), and it does double duty:
it is also what an approval stage names as its **approver pool**. So "the security
approvers" is a role: its holders are exactly the people who can clear the stage that
names it.

**A group is a collection of people** (`groups` table). It grants nothing by itself —
it hands its attached roles to every member at once, and it is what a Keycloak group
syncs into.

```
USER ──< user_roles >── ROLE ──< permissions        what you can do
  │                       ▲
  │                       └── policy_stages.approver_role   who clears a stage
  │
  └──< group_members >── GROUP ──< group_roles >── ROLE      bulk assignment
```

A user's capability is the union of the permissions on every role they hold, directly
or through a group. Nothing role-related is stored on the user.

### The permission catalogue

| Permission | Grants |
|---|---|
| `queue.view` | see the build queue and open a build |
| `run.approve` | approve/reject a stage **this role is named on** |
| `run.view_all` | see every build, not only the ones you are involved in |
| `run.cancel` | cancel a run and fail its gate |
| `run.callback.retry` | retry the Azure DevOps callback on **any** run |
| `run.callback.retry.own` | retry the callback on runs you are an approver on |
| `dashboard.view` | the dashboard and its metrics |
| `audit.view` | read (and export) the audit trail |
| `policy.manage` | create, edit and delete policies and their stages |
| `user.manage` | create and manage users and their assignments |
| `role.manage` | create and manage roles and their permissions |
| `group.manage` | create and manage groups |
| `delegation.use` | delegate your own approval authority |

### The built-in roles

Seeded on every install (they are the vocabulary of administration, so an install
without them has nobody who can grant anything). They are `is_system`: **their
permissions stay editable, but they cannot be deleted.**

| Role | Sees | Holds |
|---|---|---|
| **`user-admin`** | Users, Groups, Roles | `user.manage`, `role.manage`, `group.manage` |
| **`policy-admin`** | Policies | `policy.manage` |
| **`approver-admin`** | Queue, Dashboard, Audit | `queue.view`, `run.view_all`, `run.cancel`, `run.callback.retry`, `dashboard.view`, `audit.view` |
| **`auditor`** | everything | `queue.view`, `run.view_all`, `dashboard.view`, `audit.view` — and no action anywhere |
| *your approver roles* | Queue | `queue.view`, `run.approve`, `run.callback.retry.own`, `delegation.use` |

Each administrator is deliberately confined to one domain:

- the **user administrator** has no queue at all — no dashboard, no policies, no runs;
- the **policy administrator** sees Policies and nothing else. It can *read* the role
  catalogue (it has to pick a stage's approver role) but cannot edit roles;
- the **approver administrator** keeps the queue moving — cancels stuck runs, retries
  failed callbacks — but **cannot clear a stage**;
- the **auditor** reads everything and every action button is absent.

### There is no administrative override

**Clearing a stage takes two things: the `run.approve` permission, and the specific
role the stage names.** Managing policies, users or the queue grants neither.

This is a deliberate reversal. The service used to treat an admin as a member of every
group, so an administrator could clear any stage — and a stage whose group name was
misspelled *silently worked for them* while every real approver was locked out. Now a
typo'd role fails loudly for everyone, which is the point.

The only thing that lends approval authority is a **delegation**, and it lends exactly
that: the delegate inherits the delegator's roles for seeing and approving runs, and
`run.approve` is checked against the roles they can act with right now. A delegation
never hands over policy or user administration, whatever the delegator holds.

### Guard rails

Enforced server-side, not just hidden in the UI:

- no edit, deletion or deactivation may leave the install with **nobody holding
  `user.manage`**;
- a **built-in role cannot be deleted**;
- a role **named by a policy stage** cannot be deleted — repoint the stage first;
- you cannot delete or deactivate **your own account**;
- unknown permission strings are **dropped, not stored**, so a typo can never become a
  permission nobody can grant or revoke.

### Visibility is policy-scoped

Signing in does **not** let you see every build. A user sees a run only if they are
**involved in it**:

- they hold a role named on **any** of the run's stages (past, current or upcoming), **or**
- they **triggered** the build, **or**
- they hold **`run.view_all`**.

Managing policies or users grants no visibility whatever: a policy administrator's queue
is empty, because authoring the rules is not the same as reading what they gate. A run
outside your lane returns **404** (not 403, which would reveal it exists). This scoping
applies uniformly to the queue, run detail, status counts, the JSON API and the
notification feed. For a genuine read-only observer of everything, use `auditor`.

---

## Managing users and groups in the service

Done in the console — no Keycloak needed for it. All three pages need `user.manage` /
`role.manage` / `group.manage`, which is what the built-in **user-admin** role holds.

**Roles:** create, rename, describe and delete roles, and tick exactly which permissions
each one grants. Presets (Approver, Queue operator, Read-only auditor, Policy author, User
administrator) fill the common shapes in one click. Each role shows whether it is built-in,
whether a policy stage names it, and how many people hold it — directly or through a group.
Opening one lists every holder and how they got it.

**Groups:** create, rename, describe, delete, and choose which **roles** the group grants.
A group with no roles is flagged *inert*, because it confers nothing. Each group shows its
source (`local` created here, `keycloak` auto-synced, `system` seeded).

**Users:** create **local** accounts (username, password, roles, groups); reset a local
password; edit display name/email; activate/deactivate; assign or revoke roles directly;
add to or remove from groups; delete. The detail panel shows the **effective permissions** —
everything that person can do, from every role combined — so there is no guessing about
what an assignment actually granted. You cannot deactivate or delete yourself, and no
change may leave the system with **nobody holding `user.manage`**. Keycloak accounts appear
automatically on first sign-in and are listed alongside local ones (their password lives in
Keycloak).

Groups you assign here are **local grants** and persist across logins. On a stage, the
*Approver group* field offers the group registry as a dropdown, and the editor flags a
stage that names a group **no group matches** — closing the old "silent typo" trap.

### Keycloak users, still

You can also manage Keycloak's own users/groups in its admin console; those groups sync
into the service on login (below). The two are complementary — use the service UI for
service-managed groups and local accounts, Keycloak for your directory.

<details>
<summary>Keycloak admin-console / CLI recipe (for the identity provider side)</summary>

In the Keycloak console (<http://localhost:8081>, `admin`/`admin` in compose), switch the
realm dropdown to **approval-gate**, then **Users → Add user → Credentials → Groups**. From
the command line:

```bash
KC=/opt/keycloak/bin/kcadm.sh
kc() { docker compose exec -T keycloak $KC "$@"; }

kc config credentials --server http://localhost:8080 \
     --realm master --user admin --password admin

kc create groups -r approval-gate -s name=demo-approvers-dba
kc create users  -r approval-gate -s username=dba1 -s enabled=true \
     -s firstName=Dana -s lastName=Baker -s email=dba1@example.com
kc set-password  -r approval-gate --username dba1 --new-password 'dba1'

# Joining a group is an update on the membership path — there is no `add-groups`.
UID_=$(kc get users  -r approval-gate -q username=dba1 --fields id --format csv --noquotes | tr -d '\r')
GID_=$(kc get groups -r approval-gate -q search=demo-approvers-dba --fields id --format csv --noquotes | tr -d '\r')
kc update "users/$UID_/groups/$GID_" -r approval-gate \
     -s realm=approval-gate -s "userId=$UID_" -s "groupId=$GID_" -n

kc get "users/$UID_/groups" -r approval-gate --fields name    # confirm
```

For a **permanent** Keycloak demo user, add them to `keycloak/realm-export.json` and
recreate with `docker compose down -v && docker compose up` — the realm is only imported
into an empty Keycloak database.

</details>

---

## Keycloak group sync

When a Keycloak user signs in, `KEYCLOAK_GROUP_SYNC` decides how their token's groups relate
to the service's groups:

| Value | Behaviour |
|---|---|
| `sync` *(default)* | The token's groups are mirrored into the service (auto-creating any missing group, marked `source=keycloak`). Groups an admin assigned **locally** persist — a re-sync never wipes them. Both sets apply. |
| `owned` | Membership becomes **exactly** the token's groups; local grants are removed too. |
| `ignore` | The token's groups are ignored; all membership is assigned in the service. |

A synced group whose key equals `ADMIN_GROUP` is auto-flagged ``user.manage``, so a
Keycloak admin group confers superadmin without a manual step.

> **`sync` + a local grant** is the recommended combination (and the compose default): SSO
> feeds the bulk of membership, while an admin can still grant an extra service-managed
> group to a Keycloak user that survives their next login.

Group changes on the Keycloak side take effect at the user's **next sign-in**; local grants
take effect immediately (but a signed-in user re-reads their groups on the next request).

---

## Keycloak in docker-compose

`docker compose up` starts Keycloak alongside the service and imports
[`keycloak/realm-export.json`](../keycloak/realm-export.json): the `approval-gate` client,
a **client-dedicated group-membership mapper**, five groups and seven demo users.

| User | Password | Group |
|---|---|---|
| `admin-user` | `admin` | `user-admin` → **superadmin** |
| `lead` | `lead` | `demo-approvers-teamlead` |
| `sec1` | `sec1` | `demo-approvers-security` |
| `sec2` | `sec2` | `demo-approvers-security` |
| `relmgr` | `relmgr` | `demo-approvers-releasemgr` |
| `devapp` | `devapp` | `demo-approvers-dev` |
| `viewer` | `viewer` | — |

A **dedicated mapper** is used rather than a `groups` client scope, so the claim is always
present with no scope to request or assign — see [below](#editing-the-realm-export) for why
that matters.

### The split-issuer wrinkle

In compose the browser reaches Keycloak at `http://localhost:8081` while the app container
reaches it at `http://keycloak:8080`. The service is told both:

- `OIDC_ISSUER` — back channel (discovery, token exchange, JWKS)
- `OIDC_PUBLIC_ISSUER` — front channel (authorize, logout), rewritten for the browser
- the ID token's `iss` is accepted if it matches **either**

With a single-URL Keycloak — any real deployment — leave `OIDC_PUBLIC_ISSUER` empty and
this collapses to the ordinary case.

---

## Pointing at your own Keycloak

Remove the `keycloak` service from `docker-compose.yml` and set:

```yaml
AUTH_MODE: "keycloak"
OIDC_ISSUER: "https://keycloak.your-domain/realms/<realm>"
OIDC_PUBLIC_ISSUER: ""                  # only if the browser uses a different URL
OIDC_CLIENT_ID: "approval-gate"
OIDC_CLIENT_SECRET: "<from Keycloak>"
OIDC_SCOPES: "openid profile email"     # only scopes your realm actually defines
ADMIN_GROUP: "<your admin group>"
PUBLIC_BASE_URL: "https://approvals.your-domain"
```

In that realm, once:

1. **Clients → Create client** → *Client ID* `approval-gate` → *Client authentication*
   **On** (confidential), *Standard flow* checked → **Save**.
2. **Settings** → *Valid redirect URIs* `https://approvals.your-domain/auth/callback`;
   *Valid post logout redirect URIs* `https://approvals.your-domain/login`;
   *Web origins* `https://approvals.your-domain`.
3. **Credentials** tab → copy the client secret into `OIDC_CLIENT_SECRET`.
4. **Client scopes → `approval-gate-dedicated` → Add mapper → By configuration → Group
   Membership**: *Name* `groups`, *Token Claim Name* `groups`, **Full group path Off**,
   *Add to ID token* **On** → **Save**.
5. Create your approver groups, add members, and name those groups on policy stages.

**Step 4 is the one that matters.** Without it every user signs in as a viewer, because the
token carries no groups. A dedicated mapper needs no scope, so leave `OIDC_SCOPES` alone —
requesting a `groups` scope your realm does not define fails the whole login with
`invalid_scope`.

> ### Serve it over HTTPS
>
> Keycloak issues `AUTH_SESSION_ID` / `KC_RESTART` as `Secure; SameSite=None`. Browsers
> treat `http://localhost` as a secure context and return them, which is why the compose
> demo works — but **on any other host over plain HTTP the browser drops them and Keycloak
> answers "Cookie not found."** Terminate TLS in front of both and set
> `SESSION_HTTPS_ONLY=true`.

---

## Editing the realm export

Three things will silently break `keycloak/realm-export.json`, each fatal — a failed import
stops Keycloak from starting at all:

- **No comment keys.** `RealmRepresentation` and `ClientRepresentation` reject unknown
  fields outright, so a `"//": "…"` key anywhere fails the import. (Inside the client's
  `attributes` map is fine — that one is free-form.)
- **Do not declare `clientScopes`.** A full import *replaces* Keycloak's built-in scopes
  with whatever you list, deleting `profile`, `email`, `roles`, `web-origins`, `acr` and
  `basic`. Login then dies with `invalid_scope`. Attach mappers to the client instead.
- **`postLogoutRedirectUris` is not a client field.** It lives in
  `attributes["post.logout.redirect.uris"]`, `##`-separated.

After editing, `docker compose down -v && docker compose up` — the import only runs into an
empty Keycloak database.

---

## Local mode

```bash
AUTH_MODE=local uvicorn app.main:app --port 8080     # or hybrid, alongside Keycloak
```

Local accounts are managed on the console's **Users** page — create them, set passwords,
assign roles. With `SEED_DEMO=true` you also get ten demo accounts whose **passwords equal
their usernames**, one per administrative domain so the separation is visible immediately:

| Account | Role | Sees |
|---|---|---|
| `admin` | `user-admin` | Users, Groups, Roles — and no queue |
| `policyadmin` | `policy-admin` | Policies only |
| `queueadmin` | `approver-admin` | Queue, Dashboard, Audit — cannot approve |
| `auditor` | `auditor` | everything, with no action buttons |
| `lead`, `sec1`, `sec2`, `relmgr`, `devapp` | one approver role each | the queue, and the stage their role is named on |
| `viewer` | *(none)* | nothing until given a role |

With `SEED_DEMO=false` there are no accounts at all, so bootstrap exactly one (works in
`local` and `hybrid`):

```bash
AUTH_MODE=local SEED_DEMO=false \
BOOTSTRAP_ADMIN_USER=root BOOTSTRAP_ADMIN_PASSWORD='choose-something' \
uvicorn app.main:app --port 8080
```

It only fires when the users table is **empty** — a first-run escape hatch, not a standing
back door. Sign in as that administrator, then create the rest on the Roles and Users pages.

Passwords are PBKDF2-HMAC-SHA256, 200 000 iterations, per-user salt, compared with
`hmac.compare_digest`. Deactivated accounts (`is_active=false`) cannot sign in.

---

## Troubleshooting

**Check who the service thinks you are first.** `GET /api/me` is the fastest diagnostic:

```json
{ "username": "sec1", "displayName": "Security One", "email": "sec1@example.com",
  "role": "approver", "groups": ["demo-approvers-security"] }
```

| Symptom | Cause |
|---|---|
| `groups` is empty, everyone is a `viewer` | the group-membership mapper is missing or not in the ID token |
| Login bounces back with `invalid_scope` | `OIDC_SCOPES` names a scope the realm does not define |
| *"Cookie not found"* from Keycloak | plain HTTP on a non-localhost host — see [HTTPS](#serve-it-over-https) |
| *"Login state did not match"* | the session cookie was lost between `/auth/login` and the callback — check `SECRET_KEY` stability and any proxy stripping cookies |
| *"ID token issuer … is not trusted"* | `OIDC_ISSUER` / `OIDC_PUBLIC_ISSUER` do not cover the issuer Keycloak actually stamps |
| Approver refused on a stage they should clear | compare their `groups` to the stage's group character by character — [the typo trap](policies.md#watch-for-a-stage-naming-a-group-nobodys-in) |
| Someone added to a group still refused | they must sign out and back in |
| Keycloak container exits at startup | the realm import failed — `docker compose logs keycloak`, see [editing the realm export](#editing-the-realm-export) |
