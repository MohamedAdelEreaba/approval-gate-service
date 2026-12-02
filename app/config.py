"""Environment-driven settings (12-factor)."""
import os


def _bool(name, default):
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


def _csv(name, default):
    return [v.strip() for v in os.getenv(name, default).split(",") if v.strip()]


class Settings:
    # ---- storage ----------------------------------------------------------
    # SQLite by default so the app runs with no external service (bare `uvicorn`);
    # docker-compose overrides this with Postgres.
    DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./approvals.db")
    SECRET_KEY = os.getenv("SECRET_KEY", "dev-insecure-change-me")
    SESSION_MAX_AGE = int(os.getenv("SESSION_MAX_AGE", str(8 * 3600)))
    # Sign someone out after this long with no activity. Enforced server-side on
    # every request, because the cookie's own max-age slides forward on each
    # response and would never expire while the console is open. 0 disables.
    SESSION_IDLE_MINUTES = int(os.getenv("SESSION_IDLE_MINUTES", "30"))
    # Hard ceiling on a session's total life, however active it has been. This is
    # what stops a permanently-open tab from staying signed in for weeks.
    # 0 disables.
    SESSION_ABSOLUTE_HOURS = int(os.getenv("SESSION_ABSOLUTE_HOURS", "12"))
    # Brute-force protection on local sign-in: after this many failures for the
    # same (client IP, username) pair, further attempts are refused for the
    # lockout window regardless of whether the password is correct. 0 disables.
    LOGIN_MAX_ATTEMPTS = int(os.getenv("LOGIN_MAX_ATTEMPTS", "5"))
    LOGIN_LOCKOUT_MINUTES = int(os.getenv("LOGIN_LOCKOUT_MINUTES", "15"))
    SESSION_HTTPS_ONLY = _bool("SESSION_HTTPS_ONLY", False)
    # Global session generation. Bump this (and restart) to log EVERYONE out at
    # once — e.g. after a security event — without rotating SECRET_KEY. Existing
    # cookies carry the epoch they were minted at and stop being honored.
    SESSION_EPOCH = int(os.getenv("SESSION_EPOCH", "0"))

    # ---- authentication ---------------------------------------------------
    # keycloak: only OIDC login.
    # local:    only username/password accounts (bare uvicorn, tests).
    # hybrid:   BOTH at once — Keycloak is primary, local accounts stay available
    #           as a break-glass path. Users, groups and RBAC are owned by the
    #           service; Keycloak feeds group membership on login (see sync).
    AUTH_MODE = os.getenv("AUTH_MODE", "local").strip().lower()

    # When Keycloak is enabled, how its token's groups relate to service groups:
    #   sync   mirror the token's groups into the service on each login (auto-
    #          creating missing ones); admins may ALSO assign local groups, which
    #          persist. (default)
    #   owned  membership for a Keycloak user is exactly the token's groups.
    #   ignore ignore the token's groups entirely; all membership is assigned in
    #          the service.
    KEYCLOAK_GROUP_SYNC = os.getenv("KEYCLOAK_GROUP_SYNC", "sync").strip().lower()

    OIDC_ISSUER = os.getenv("OIDC_ISSUER", "").rstrip("/")
    # Issuer as reached from the browser. In docker-compose the app talks to
    # Keycloak on the internal hostname while the browser uses localhost; when
    # they differ, set this to the browser-facing one.
    OIDC_PUBLIC_ISSUER = os.getenv("OIDC_PUBLIC_ISSUER", "").rstrip("/")
    OIDC_CLIENT_ID = os.getenv("OIDC_CLIENT_ID", "approval-gate")
    OIDC_CLIENT_SECRET = os.getenv("OIDC_CLIENT_SECRET", "")
    # Only request scopes the realm actually defines — Keycloak fails the whole
    # login with invalid_scope otherwise. Group membership comes from a mapper on
    # the client, so it needs no scope of its own.
    OIDC_SCOPES = os.getenv("OIDC_SCOPES", "openid profile email")
    # Token claim carrying group membership (Keycloak group-membership mapper).
    OIDC_GROUPS_CLAIM = os.getenv("OIDC_GROUPS_CLAIM", "groups")
    # The role granted to the bootstrap administrator on an empty install. After
    # that, capability is governed entirely by each role's permission list
    # (managed in the UI), never by a role's name.
    ADMIN_ROLE = os.getenv("ADMIN_ROLE", os.getenv("ADMIN_GROUP", "user-admin"))
    # The role named by the fallback stage when no policy matches a build and
    # NO_POLICY_BEHAVIOR=hold. Its holders review the orphaned build.
    UNMATCHED_ROLE = os.getenv("UNMATCHED_ROLE", "approver-admin")
    # Public base URL of THIS service — used to build the OIDC redirect URI.
    PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "http://localhost:8080").rstrip("/")

    # ---- Active Directory / LDAP integration -----------------------------
    # Configuration for corporate Active Directory. The RECOMMENDED path is to
    # federate AD into Keycloak (User Federation → LDAP) and keep AUTH_MODE=keycloak
    # /hybrid — the app then treats AD users like any Keycloak identity, no code
    # change. These settings describe that AD for documentation, health checks and a
    # future direct-bind path; the bind password stays in the environment, never the
    # settings table. See docs/active-directory.md.
    AD_ENABLED = _bool("AD_ENABLED", False)
    AD_HOST = os.getenv("AD_HOST", "")                       # dc01.corp.example.com
    AD_PORT = int(os.getenv("AD_PORT", "389"))
    AD_USE_SSL = _bool("AD_USE_SSL", False)                  # LDAPS on 636
    AD_BASE_DN = os.getenv("AD_BASE_DN", "")                 # DC=corp,DC=example,DC=com
    AD_BIND_DN = os.getenv("AD_BIND_DN", "")                 # service account for lookups
    AD_BIND_PASSWORD = os.getenv("AD_BIND_PASSWORD", "")     # kept in env only
    AD_USER_FILTER = os.getenv("AD_USER_FILTER", "(sAMAccountName={username})")
    AD_GROUP_ATTR = os.getenv("AD_GROUP_ATTR", "memberOf")   # claim/attr carrying groups

    # ---- intake -----------------------------------------------------------
    # Shared secret the pipeline must send on POST /api/checks
    # (X-Gate-Token header). Empty disables the check — dev only.
    INTAKE_TOKEN = os.getenv("INTAKE_TOKEN", "")

    # ---- Azure DevOps callback -------------------------------------------
    # true  = never make an outbound call, just log what would have been sent.
    # false = really POST the TaskCompleted event to the callback's planUrl.
    #         Point planUrl at scripts/ado_callback_server.py to exercise the full
    #         round trip with no Azure DevOps in the loop.
    ADO_MOCK = _bool("ADO_MOCK", False)
    # Which CI gate a build reports back to when its callback names none explicitly.
    # "azure_devops" (the async Invoke-REST-API check) or "webhook" (a generic signed
    # POST for GitHub Actions / GitLab / Jenkins / anything). A build can override this
    # per-callback with callback["provider"].
    DEFAULT_GATE_PROVIDER = os.getenv("DEFAULT_GATE_PROVIDER", "azure_devops").strip().lower()
    ADO_TIMEOUT_SECONDS = float(os.getenv("ADO_TIMEOUT_SECONDS", "20"))
    ADO_VERIFY_SSL = _bool("ADO_VERIFY_SSL", True)
    # SSRF guard: if set, the callback's planUrl host must be one of these
    # (comma-separated hostnames). Empty = no host restriction (still gated by
    # INTAKE_TOKEN). The scheme is always restricted to http/https regardless.
    ADO_ALLOWED_CALLBACK_HOSTS = _csv("ADO_ALLOWED_CALLBACK_HOSTS", "")
    # Fernet key (urlsafe-base64, 32 bytes) that encrypts the callback authToken at
    # rest. Empty = derive one from SECRET_KEY (works, but a dedicated key is better).
    CALLBACK_ENC_KEY = os.getenv("CALLBACK_ENC_KEY", "")
    # Failed callbacks are retried by the scheduler with exponential backoff, up to
    # this many total attempts before they stop (an admin can still retry by hand).
    CALLBACK_MAX_ATTEMPTS = int(os.getenv("CALLBACK_MAX_ATTEMPTS", "8"))
    CALLBACK_RETRY_BASE_SECONDS = int(os.getenv("CALLBACK_RETRY_BASE_SECONDS", "30"))

    # ---- background scheduler --------------------------------------------
    # A single in-process loop that retries failed callbacks, expires overdue runs
    # punctually, and sends "expiring soon" reminders. Disable if you run expiry
    # from cron instead, or run multiple workers (only one should schedule).
    SCHEDULER_ENABLED = _bool("SCHEDULER_ENABLED", True)
    SCHEDULER_INTERVAL_SECONDS = int(os.getenv("SCHEDULER_INTERVAL_SECONDS", "30"))
    # Send a reminder when a pending run is within this many hours of expiry (0=off).
    REMINDER_BEFORE_HOURS = int(os.getenv("REMINDER_BEFORE_HOURS", "12"))

    # ---- outbound notifications ------------------------------------------
    # Where to announce events (build arrived / stage open for a group / decided /
    # expiring soon). All optional; each is off unless configured.
    NOTIFY_WEBHOOK_URL = os.getenv("NOTIFY_WEBHOOK_URL", "")          # generic JSON POST
    NOTIFY_SLACK_WEBHOOK_URL = os.getenv("NOTIFY_SLACK_WEBHOOK_URL", "")
    # Interactive Slack approvals. With a signing secret set, stage-open messages
    # carry Approve/Reject buttons and Slack posts the click back to
    # /api/integrations/slack/interactions (verified with this secret). Resolving
    # WHO clicked to an app account needs the bot token (users.info → email).
    SLACK_SIGNING_SECRET = os.getenv("SLACK_SIGNING_SECRET", "")
    SLACK_BOT_TOKEN = os.getenv("SLACK_BOT_TOKEN", "")
    SMTP_HOST = os.getenv("SMTP_HOST", "")
    SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
    SMTP_USER = os.getenv("SMTP_USER", "")
    SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
    SMTP_STARTTLS = _bool("SMTP_STARTTLS", True)
    NOTIFY_EMAIL_FROM = os.getenv("NOTIFY_EMAIL_FROM", "")
    # Which events to emit (comma list): created, stage_open, decided, expiring.
    NOTIFY_EVENTS = _csv("NOTIFY_EVENTS",
                         "created,stage_open,decided,expiring,escalated,sla_breached,rechecked")
    NOTIFY_TIMEOUT_SECONDS = float(os.getenv("NOTIFY_TIMEOUT_SECONDS", "10"))

    # ---- metrics ----------------------------------------------------------
    # Expose Prometheus text metrics at /metrics (no auth — scrape from inside).
    METRICS_ENABLED = _bool("METRICS_ENABLED", True)

    # ---- schema -----------------------------------------------------------
    # true  = create any missing tables on startup (create_all) — convenient for
    #         dev/SQLite/tests. It never ALTERS an existing table.
    # false = manage the schema with Alembic instead (`alembic upgrade head`),
    #         the right choice for a long-lived production database.
    AUTO_CREATE_TABLES = _bool("AUTO_CREATE_TABLES", True)

    # ---- queue ------------------------------------------------------------
    # parallel: every pending run is actionable.
    # fifo:     only the OLDEST pending run per environment is actionable
    #           (serialized deploys); the rest show "waiting behind".
    QUEUE_MODE = os.getenv("QUEUE_MODE", "parallel").strip().lower()
    APPROVAL_TTL_HOURS = int(os.getenv("APPROVAL_TTL_HOURS", "72"))

    # Reject an intake whose `payload` serializes larger than this (bytes). Guards
    # against a single oversized build filling the database. 0 disables the check.
    MAX_PAYLOAD_BYTES = int(os.getenv("MAX_PAYLOAD_BYTES", str(256 * 1024)))

    # Builds per page on the queue.
    QUEUE_PAGE_SIZE = max(1, int(os.getenv("QUEUE_PAGE_SIZE", "12")))
    # How often the UI asks whether new builds have arrived. 0 disables the
    # notification bar entirely.
    NOTIFY_POLL_SECONDS = int(os.getenv("NOTIFY_POLL_SECONDS", "15"))

    # What happens when a build arrives and no policy matches it:
    #   hold          one stage requiring UNMATCHED_ROLE (safe default — never
    #                 auto-passes a gate because a policy was deleted/mistyped)
    #   auto_approve  no stages; report success back immediately
    #   reject        refuse the intake call with 409 so the pipeline fails loudly
    NO_POLICY_BEHAVIOR = os.getenv("NO_POLICY_BEHAVIOR", "hold").strip().lower()

    # ---- demo -------------------------------------------------------------
    # true  = populate demo groups, policies and a few queued builds on first run.
    # false = start completely empty: no policies, no users, no runs. You then
    #         create the groups/users in Keycloak and the policies in /admin.
    SEED_DEMO = _bool("SEED_DEMO", True)

    # Escape hatch for an empty install: creates ONE local admin account if the
    # users table is empty, so there is someone to sign in as and configure the
    # rest. Works in local and hybrid modes.
    BOOTSTRAP_ADMIN_USER = os.getenv("BOOTSTRAP_ADMIN_USER", "")
    BOOTSTRAP_ADMIN_PASSWORD = os.getenv("BOOTSTRAP_ADMIN_PASSWORD", "")

    ENVIRONMENTS = _csv("ENVIRONMENTS", "demoDev,demoTest,pipelineTesting")

    @property
    def browser_issuer(self):
        return self.OIDC_PUBLIC_ISSUER or self.OIDC_ISSUER

    @property
    def keycloak_enabled(self):
        """Is OIDC login offered? True in keycloak and hybrid modes."""
        return self.AUTH_MODE in ("keycloak", "hybrid")

    @property
    def local_enabled(self):
        """Are local username/password accounts offered? True in local and hybrid."""
        return self.AUTH_MODE in ("local", "hybrid")

    def source_allowed(self, auth_source: str) -> bool:
        """Is a session/account of this origin usable under the current mode?"""
        if auth_source == "keycloak":
            return self.keycloak_enabled
        return self.local_enabled


settings = Settings()
