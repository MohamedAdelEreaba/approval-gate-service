# Frontend (Angular)

The console is an **Angular 22 + Angular Material 22** single-page app in
[`frontend/`](../frontend/). It is its **own service** — an nginx image that serves the
built bundle and reverse-proxies the API to the backend on one origin, so it authenticates
with the ordinary session cookie and **no tokens ever reach the browser** (see
[Two services](#two-services)).

| Piece | Version |
|---|---|
| Node | **24.18 LTS** ("Krypton") — pinned in the Dockerfile |
| npm | **11.16** (ships with Node 24) |
| Angular / Angular Material | **22.0** |
| TypeScript | **6.0** — the version Angular 22 peers on (`>=6.0 <6.1`), *not* the newer 7.x |
| Builder | `@angular/build:application` |

- [Two services](#two-services)
- [Developing](#developing)
- [Layout](#layout)
- [Authentication and roles](#authentication-and-roles)
- [Fonts and icons](#fonts-and-icons)
- [Security response headers](#security-response-headers)
- [Boards](#boards)
- [Theming](#theming)
- [The legacy console is gone](#the-legacy-console-is-gone)

---

## Two services

The frontend and backend are **separate, independently deployable images**.

```
browser ──▶ frontend service (nginx, :8080)  ── serves the SPA
                    │
                    ├─ /api/*, /auth/*, /logout ─▶ backend service (uvicorn, :8000)
                    └─ everything else           ─▶ index.html (client-side routes)
```

Only the **frontend** publishes a port. The backend is reachable solely on the
internal network — `expose: 8000`, no `ports:` — so nothing but the gateway can
talk to it.

**Why a reverse proxy and not two public origins.** The console authenticates
with a same-origin **session cookie** (there is no token in the browser). One
public origin means no CORS, no `SameSite=None`, and no CSRF-token plumbing — the
browser only ever sees `:8080`. The nginx config
([`frontend/nginx.conf`](../frontend/nginx.conf)) proxies exactly the paths the
backend owns and serves the SPA for the rest:

- **`/api/*`** — the JSON API. The backend sets its own security headers on these
  responses; nginx does not add a second CSP (two are intersected by the browser).
- **`/auth/*`, `/logout`** — the Keycloak authorization-code redirects, which
  cannot be JSON and must stay on this origin.
- **`/healthz`** — proxied, so an external probe checks the whole path.
- **`/metrics`** is deliberately **not** proxied: it is unauthenticated, so it
  stays reachable only inside the network, scraped straight off the backend.
- **everything else** — hashed assets are cached `immutable` for a year;
  `index.html` is `no-store`; any other path returns the shell so a deep link like
  `/users/7` survives a refresh.

`nginx:alpine` renders `${BACKEND_HOST}` / `${BACKEND_PORT}` from the environment
at startup, so the same image points at any backend service name without a rebuild.

The images are small and single-purpose: **frontend ≈ 49 MB** (nginx + the built
bundle, no Node), **backend ≈ 212 MB** (Python, no Node and no static files). A
UI-only change rebuilds and redeploys the frontend and never touches the backend.

### Going to separate origins

If you ever must host the app at `app.example.com` and the API at
`api.example.com`, the proxy comes out — but then the cookie is cross-site, and
you take on what the same-origin setup avoids: `Access-Control-Allow-Origin` with
credentials on the backend, `Set-Cookie … SameSite=None; Secure`, and CSRF
protection on every mutating endpoint (or dropping cookies for OIDC token/PKCE,
which puts tokens back in the browser). The proxy topology is the recommended one
precisely because it keeps all of that off the table.

## Developing

Against the stack already running on `:8080` (or a backend on `:8000`):

```bash
cd frontend
npm install
npm start          # http://localhost:4200
```

`proxy.conf.json` forwards `/api`, `/auth` and `/logout` to `:8080` (the gateway),
so the dev server shares the real session cookie and there is no CORS to
configure. Point it at `:8000` instead to talk to the backend directly — either
works, because the dev server is itself a same-origin proxy.

```bash
npm run build      # production bundle into dist/frontend/browser
```

## Layout

```
frontend/src/app/
  core/          services with no UI of their own
    auth.service.ts        the signed-in identity, as signals
    auth.interceptor.ts    forces withCredentials; 401 → /login
    guards.ts              authGuard, permissionGuard(...), landingFor()
    api.service.ts         queue, run detail, decisions, notifications
    admin-api.service.ts   policies, roles, groups, users, audit, delegations, metrics
    notify.service.ts      polls /api/notifications for the toolbar bell
    ui.service.ts          ToastService + ThemeService
    models.ts              the API's DTOs
    pipes.ts               `ago`, `duration`
  shell/         the chrome: sidenav, toolbar, bell, user menu
  shared/        status chip, stage track
  features/      one folder per screen (login, queue, run-detail, dashboard,
                 policies, roles, groups, users, audit, delegations)
```

Every component is **standalone**; feature routes are lazily loaded in
[`app.routes.ts`](../frontend/src/app/app.routes.ts).

## Authentication and roles

`APP_INITIALIZER` resolves `GET /api/me` **before** the first route renders, so guards see a
settled identity and the login screen never flashes for an already-signed-in user.

The login screen is **local-first**: it renders the username/password form whenever
`localEnabled` is set, and adds *Continue with Keycloak* only when `keycloakEnabled` comes
back true from `GET /api/auth/config`. When `SEED_DEMO` is on it also offers click-to-fill
demo accounts.

Guards check **permissions**, exactly as the server does — and the server enforces them
again regardless, so hiding a control is a courtesy, not the control:

| Route | Needs |
|---|---|
| `/queue`, `/runs/:id` | `queue.view` |
| `/dashboard` | `dashboard.view` |
| `/audit` | `audit.view` |
| `/policies`, `/policies/:id` | `policy.manage` |
| `/users` | `user.manage` |
| `/groups` | `group.manage` |
| `/roles` | `role.manage` |
| `/delegations` | signed in |

`AuthService.can(...)` is the single question the UI asks, reading `permissions` from
`GET /api/me`. The nav lists only what the current user can reach, and **every action
button is gated the same way** — which is why an auditor sees the whole system and not one
button. There is no fixed home page: `landingFor()` sends each person to the first route
their permissions allow, because a user administrator has no queue to land on.

Since the interface is rendered from permissions rather than role names, a role edited on
the server changes the UI on the next sign-in with no frontend release.

## Fonts and icons

Roboto, Roboto Mono and Material Symbols are loaded from **Google Fonts**, declared in
`index.html`. The CSP allows exactly those two origins (`fonts.googleapis.com` for the
stylesheet, `fonts.gstatic.com` for the font files) and nothing else.

> **Self-hosting was attempted and reverted.** Vendoring the fonts — and subsetting
> Material Symbols to only the glyphs this app uses — would remove the third-party origin
> and make the console work on an air-gapped network. It is still worth doing. But the
> icon font is **ligature-addressed**: markup says `<span class="material-symbols-outlined">delete</span>`
> and the font substitutes the word for a glyph. The subset Google returns for
> `icon_names=` did not substitute in practice, so every icon rendered as an empty box.
> Anyone retrying this must verify **rendered output in a real browser**, not just that
> the font file downloads — a 200 on the `.woff2` proves nothing about whether glyphs appear.

## Security response headers

[`app/headers.py`](../app/headers.py) stamps every response:

| Header | Value |
|---|---|
| `Content-Security-Policy` | `default-src 'self'`, `script-src 'self'`, `frame-ancestors 'none'`, `object-src 'none'`, `base-uri 'self'`; the Google Fonts origins are allowed for `style-src`/`font-src` only |
| `X-Content-Type-Options` | `nosniff` |
| `X-Frame-Options` | `DENY` |
| `Referrer-Policy` | `no-referrer` |
| `Permissions-Policy` | camera, microphone, geolocation all denied |
| `Strict-Transport-Security` | only when `SESSION_HTTPS_ONLY=true` |

`script-src` stays locked to `'self'` — the directive that actually matters — and the built
`index.html` contains no inline script. Critical-CSS inlining is **disabled** in
`angular.json` precisely because it emits `<link media="print" onload="this.media='all'">`,
an inline event handler that a strict `script-src` blocks; the result was the stylesheet
never activating and every icon rendering as its literal name. `style-src` keeps
`'unsafe-inline'` because Angular injects component styles as inline `<style>` elements;
an inline *style* cannot execute script, and removing it would require the CSP-nonce
integration.

**`/api/docs` is deliberately exempt.** Swagger UI loads its bundle from a CDN and runs an
inline initializer, so a strict policy would just break the page. The always-safe
`nosniff` still applies there.

This is defence in depth, not the primary control: Angular escapes interpolated text, and
`safe_url` neutralizes the one attacker-influenced field rendered as a link (see below).

> **Watch the MIME types.** `nosniff` turns a wrong `Content-Type` into a hard failure.
> Python's `mimetypes` table has no `.woff2` entry, so `FileResponse` served fonts as
> `text/plain` and browsers rejected them — every icon vanished. [`app/spa.py`](../app/spa.py)
> now registers the webfont types explicitly, and a test pins it.

## Boards

Every list screen — queue, policies, roles, groups, users, audit — is a **board** and
behaves the same way:

- **Paginated** server-side. All of them return one envelope,
  `{ items, page, pages, pageSize, total }`, so a single
  [`ag-paginator`](../frontend/src/app/shared/board-controls.component.ts) drives them
  all. Page size is chooseable (10/25/50/100).
- **Grid or list**, switched by `ag-view-toggle` and remembered per board in
  `localStorage` (`ag-view-<board>`), so someone who prefers dense tables keeps them.
- **Text filter** via `?q=`, matching the fields that identify a row (a role also
  matches on its permissions, a policy on its match patterns).
- **Rows open a page, never a drawer.** `/users/:id`, `/roles/:id`, `/groups/:id`,
  `/policies/:id` and `/runs/:id` are all real routes, so a record can be linked,
  bookmarked and opened in a new tab, and the back button behaves.

Pickers that genuinely need the whole catalogue (a stage choosing its approver role,
a user being assigned a role) call `allRoles()` / `allGroups()`, which is just the same
endpoint with a large `pageSize` — there is no second, unpaginated route to keep in sync.

## Theming

Angular Material **M3** with an azure primary, defined once in
[`styles.scss`](../frontend/src/styles.scss). Light and dark are both real themes: the dark
one is applied by a `.dark` class on `<html>` that `ThemeService` toggles and persists in
`localStorage`, defaulting to the OS `prefers-color-scheme`. App-level colours (surfaces,
borders, per-status accents) are CSS custom properties redefined per theme, so components
never hard-code a colour.

## The legacy console is gone

The server-rendered UI that used to live at `/legacy` has been **removed** now that the SPA
covers everything it did. `app/admin.py`, `app/admin_rbac.py`, `app/delegate_routes.py`,
`app/templating.py`, `app/templates/` and `app/static/` are deleted; `app/web.py` is down to
the three redirect-based auth endpoints that cannot be JSON (`/auth/login`,
`/auth/callback`, `/logout`); and `app/spa.py` reserves only `/api`, `/auth`, `/healthz`,
`/metrics` and `/docs`.

One security control moved rather than disappeared: `safe_url` — which neutralizes a
`javascript:` build URL arriving through the intake payload — now lives in
[`app/util.py`](../app/util.py) and is applied to `runUrl` **at the API boundary**, so no
client can be handed a dangerous href in the first place.
