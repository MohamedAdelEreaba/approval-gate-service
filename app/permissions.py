"""The permission catalogue — the single vocabulary of "what may I do".

Every guard in the service asks one question: does this user hold this permission?
Nothing checks a role *name*, so an operator can compose whatever roles their
organisation actually needs without touching code.

Roles are the only thing that carries permissions. A user holds a role directly,
or inherits it from a group they belong to.
"""

# ---- the catalogue ---------------------------------------------------------
QUEUE_VIEW = "queue.view"
RUN_VIEW_ALL = "run.view_all"
RUN_APPROVE = "run.approve"
RUN_CANCEL = "run.cancel"
RUN_RETRY_ANY = "run.callback.retry"
RUN_RETRY_OWN = "run.callback.retry.own"
POLICY_MANAGE = "policy.manage"
USER_MANAGE = "user.manage"
ROLE_MANAGE = "role.manage"
GROUP_MANAGE = "group.manage"
AUDIT_VIEW = "audit.view"
DASHBOARD_VIEW = "dashboard.view"
DELEGATION_USE = "delegation.use"
I18N_MANAGE = "i18n.manage"
SETTINGS_MANAGE = "settings.manage"
FREEZE_MANAGE = "freeze.manage"
SYSTEM_BACKUP = "system.backup"

# Ordered for the role editor: (permission, group heading, human description).
CATALOGUE = [
    (QUEUE_VIEW, "Queue", "See the build queue and open a build"),
    (RUN_APPROVE, "Queue", "Approve or reject a stage this role is named on"),
    (RUN_VIEW_ALL, "Queue", "See every build, not just the ones this role is involved in"),
    (RUN_CANCEL, "Operations", "Cancel a run and fail its gate"),
    (RUN_RETRY_ANY, "Operations", "Retry the Azure DevOps callback on any run"),
    (RUN_RETRY_OWN, "Operations", "Retry the callback on runs this role can act on"),
    (DASHBOARD_VIEW, "Operations", "See the dashboard and its metrics"),
    (AUDIT_VIEW, "Operations", "Read the audit trail"),
    (POLICY_MANAGE, "Administration", "Create, edit and delete approval policies and their stages"),
    (USER_MANAGE, "Administration", "Create and manage users and their assignments"),
    (ROLE_MANAGE, "Administration", "Create and manage roles and their permissions"),
    (GROUP_MANAGE, "Administration", "Create and manage groups"),
    (I18N_MANAGE, "Administration", "Manage languages and edit the interface translations"),
    (SETTINGS_MANAGE, "Administration", "Change runtime settings and system configuration"),
    (SYSTEM_BACKUP, "Administration", "Export and restore full-system backups (all data)"),
    (FREEZE_MANAGE, "Operations", "Manage change-freeze windows (release blackouts)"),
    (DELEGATION_USE, "Personal", "Delegate own approval authority while away"),
]

ALL = [p for p, _, _ in CATALOGUE]
_VALID = set(ALL)


def clean(values) -> list[str]:
    """Keep only known permissions, de-duplicated, in catalogue order.

    Unknown strings are dropped rather than stored: a typo must never silently
    become a permission nobody can grant or revoke.
    """
    wanted = {str(v).strip() for v in (values or [])}
    return [p for p in ALL if p in wanted and p in _VALID]


# ---- built-in roles --------------------------------------------------------
# Seeded on first run and flagged `is_system` so they cannot be deleted out from
# under the service. Their permissions ARE editable — these are a starting point,
# not a straitjacket.
R_USER_ADMIN = "user-admin"
R_POLICY_ADMIN = "policy-admin"
R_APPROVER_ADMIN = "approver-admin"
R_AUDITOR = "auditor"

SYSTEM_ROLES = [
    (R_USER_ADMIN, "User administrator",
     "Manages identity (users, groups, roles), interface translations, system "
     "settings and backups. Cannot approve or edit policies.",
     [USER_MANAGE, ROLE_MANAGE, GROUP_MANAGE, I18N_MANAGE, SETTINGS_MANAGE, SYSTEM_BACKUP]),

    (R_POLICY_ADMIN, "Policy administrator",
     "Authors the approval policies and their stages. Sees nothing else.",
     [POLICY_MANAGE]),

    (R_APPROVER_ADMIN, "Approver administrator",
     "Keeps the queue moving: sees every build, cancels stuck runs, retries "
     "failed callbacks and manages change-freeze windows. Does not clear stages itself.",
     [QUEUE_VIEW, RUN_VIEW_ALL, RUN_CANCEL, RUN_RETRY_ANY, DASHBOARD_VIEW, AUDIT_VIEW,
      FREEZE_MANAGE]),

    (R_AUDITOR, "Auditor",
     "Read-only oversight. Sees every build, the dashboard and the audit trail, "
     "with no action available anywhere.",
     [QUEUE_VIEW, RUN_VIEW_ALL, DASHBOARD_VIEW, AUDIT_VIEW]),
]

# What an approver role gets when created through the UI's "approver" preset.
APPROVER_PRESET = [QUEUE_VIEW, RUN_APPROVE, RUN_RETRY_OWN, DELEGATION_USE]
