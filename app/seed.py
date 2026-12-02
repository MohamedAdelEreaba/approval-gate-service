"""First-run data: the built-in roles, demo approver roles, policies and a queue.

The demo role keys match the group names in `keycloak/realm-export.json`, so a
Keycloak login lands people in a group whose roles line up with the policies.
"""
import logging

from sqlalchemy import func, select

from .config import settings
from . import permissions as perms
from .models import (SRC_LOCAL, SRC_SYSTEM, ApprovalPolicy, ApprovalRun,
                    PolicyStage, Role, User)
from .rbac import assign_role, ensure_role_seed, get_role
from .security import hash_password

log = logging.getLogger("approval.seed")

# Demo approver roles, seeded alongside the built-in ones. Each approval stage
# names exactly one of these, so "who clears this stage" is one role.
R_TEAMLEAD = "demo-approvers-teamlead"
R_SECURITY = "demo-approvers-security"
R_RELEASE = "demo-approvers-releasemgr"
R_DEV = "demo-approvers-dev"

# key, display name, description — all get the standard approver permissions.
DEMO_APPROVER_ROLES = [
    (R_TEAMLEAD, "Team Leads", "Clears the team-lead sign-off stage."),
    (R_SECURITY, "Security Reviewers", "Clears the security review stage."),
    (R_RELEASE, "Release Managers", "Clears the release-manager stage."),
    (R_DEV, "Dev Approvers", "Clears the dev environment gate."),
]

# username, password, display name, roles — LOCAL accounts / demo only.
DEMO_USERS = [
    ("admin", "admin", "User Admin", [perms.R_USER_ADMIN]),
    ("policyadmin", "policyadmin", "Policy Admin", [perms.R_POLICY_ADMIN]),
    ("queueadmin", "queueadmin", "Approver Admin", [perms.R_APPROVER_ADMIN]),
    ("auditor", "auditor", "Auditor", [perms.R_AUDITOR]),
    ("lead", "lead", "Team Lead", [R_TEAMLEAD]),
    ("sec1", "sec1", "Security One", [R_SECURITY]),
    ("sec2", "sec2", "Security Two", [R_SECURITY]),
    ("relmgr", "relmgr", "Release Manager", [R_RELEASE]),
    ("devapp", "devapp", "Dev Approver", [R_DEV]),
    ("viewer", "viewer", "Read Only", []),
]

# key, name, (pipeline, environment, branch), priority, description, stages
DEMO_POLICIES = [
    ("demo-test-standard", "Demo App — Test (3 stages)",
     ("*", "demoTest", "test"), 10,
     "Standard gate for the test environment: team lead, then two security "
     "reviewers, then the release manager.",
     [("Team lead sign-off", R_TEAMLEAD, 1,
       "Confirm the services and version bumps are the ones you expect."),
      ("Security review", R_SECURITY, 2,
       "Two security reviewers must agree. Check the PR description and work items."),
      ("Release manager", R_RELEASE, 1,
       "Final go/no-go for the release window.")]),

    ("demo-dev-light", "Demo App — Dev (single stage)",
     ("*", "demoDev", "*"), 10,
     "Light gate for dev: one approval from the dev approvers group.",
     [("Dev gate", R_DEV, 1, "Sanity check before deploying to dev.")]),

    ("catch-all", "Everything else — platform review",
     ("*", "*", "*"), 0,
     "Fallback for builds that match no other policy: one platform admin.",
     [("Platform review", perms.R_APPROVER_ADMIN, 1,
       "No specific policy matched this build — review it or add one.")]),
]


def _seed_system_roles(db):
    """The built-in roles. Always seeded — including on a clean install — because
    without them nobody can administer anything.

    They are `is_system`, so they cannot be deleted; their permissions stay fully
    editable, because every organisation draws these lines slightly differently.
    """
    made = 0
    for key, name, description, permissions in perms.SYSTEM_ROLES:
        if get_role(db, key) is None:
            ensure_role_seed(db, key, name=name, description=description,
                             permissions=permissions, source=SRC_SYSTEM,
                             is_system=True)
            made += 1
    if made:
        db.commit()
        log.info("seeded %d built-in roles", made)


def _bootstrap_admin(db):
    """One local administrator for an otherwise empty install.

    Fires in local/hybrid mode when there are no users at all, so there is someone
    to sign in as and configure the rest. They get the user-admin role — enough to
    create every other role and hand it out, and nothing more. Deliberately NOT an
    approver: the first thing this account should do is delegate.
    """
    if not settings.local_enabled or not settings.BOOTSTRAP_ADMIN_USER:
        return
    if db.execute(select(func.count(User.id))).scalar_one():
        return
    role = get_role(db, settings.ADMIN_ROLE) or ensure_role_seed(
        db, settings.ADMIN_ROLE, name="User administrator",
        permissions=[perms.USER_MANAGE, perms.ROLE_MANAGE, perms.GROUP_MANAGE],
        source=SRC_SYSTEM, is_system=True)
    user = User(username=settings.BOOTSTRAP_ADMIN_USER,
                password_hash=hash_password(settings.BOOTSTRAP_ADMIN_PASSWORD),
                display_name=settings.BOOTSTRAP_ADMIN_USER, auth_source=SRC_LOCAL,
                is_active=True)
    db.add(user)
    db.flush()
    assign_role(db, user, role, source=SRC_LOCAL, added_by="bootstrap")
    db.commit()
    log.warning("bootstrapped local admin %r with the %r role — change or remove "
                "BOOTSTRAP_ADMIN_* once real accounts exist",
                settings.BOOTSTRAP_ADMIN_USER, role.key)


def _seed_demo_roles(db):
    """The demo approver roles. Only when the queue is empty of roles beyond the
    built-ins, so a configured install is never re-seeded."""
    if db.execute(select(func.count(Role.id))).scalar_one() > len(perms.SYSTEM_ROLES):
        return
    for key, name, desc in DEMO_APPROVER_ROLES:
        ensure_role_seed(db, key, name=name, description=desc,
                         permissions=perms.APPROVER_PRESET, source=SRC_SYSTEM)
    db.commit()
    log.info("seeded %d approver roles", len(DEMO_APPROVER_ROLES))


def _seed_users(db):
    """Local demo accounts — created in local and hybrid modes."""
    if not settings.local_enabled:
        return
    if db.execute(select(func.count(User.id))).scalar_one():
        return
    for username, password, display, role_keys in DEMO_USERS:
        user = User(username=username, password_hash=hash_password(password),
                    display_name=display, email=f"{username}@example.com",
                    auth_source=SRC_LOCAL, is_active=True)
        db.add(user)
        db.flush()
        for key in role_keys:
            role = get_role(db, key)
            if role:
                assign_role(db, user, role, source=SRC_LOCAL, added_by="seed")
    db.commit()
    log.info("seeded %d local demo accounts", len(DEMO_USERS))


def _seed_policies(db):
    if db.execute(select(func.count(ApprovalPolicy.id))).scalar_one():
        return
    for key, name, (pipe, env, branch), priority, desc, stages in DEMO_POLICIES:
        policy = ApprovalPolicy(
            key=key, name=name, description=desc,
            pipeline_pattern=pipe, environment_pattern=env, branch_pattern=branch,
            priority=priority, enabled=True, requester_cannot_approve=True,
            updated_by="seed")
        for i, (stage_name, role, minimum, instructions) in enumerate(stages, start=1):
            policy.stages.append(PolicyStage(
                order_index=i, name=stage_name, approver_role=role,
                min_approvals=minimum, instructions=instructions))
        db.add(policy)
    db.commit()
    log.info("seeded %d approval policies", len(DEMO_POLICIES))


def _demo_payload(name):
    """A minimal, self-contained release preview for the seeded queue.

    Kept inline rather than importing a simulator: the service ships no mock code
    (the pipeline simulator lives in scripts/). This is just enough to make the
    demo queue non-empty on first run.
    """
    return {
        "services": [{"name": name, "buildtype": "MINOR", "current": "1.4.2-beta.7",
                      "next": "1.5.0-beta.0", "image": name, "path": f"services/{name}"}],
        "workItems": [{"id": "4821", "title": "Refresh-token rotation",
                       "type": "User Story", "state": "Done",
                       "url": "https://azuredevops.example/_workitems/edit/4821"}],
        "pr": {"id": "312", "title": f"feat({name}): rotate refresh tokens",
               "url": "https://azuredevops.example/_git/app/pullrequest/312",
               "createdBy": "Dev One", "completedBy": "Release Lead",
               "description": "## Why\nSeeded demo build.\n\n- Populates the queue on first run"},
        "commits": [{"id": "a1b2c3d4e5f6a7b8", "shortId": "a1b2c3d",
                     "message": f"feat({name}): rotate refresh tokens", "author": "Dev One"}],
    }


def _seed_runs(db):
    """A few builds already waiting, so the queue isn't empty on first load."""
    if db.execute(select(func.count(ApprovalRun.id))).scalar_one():
        return

    from .service import intake

    demo = [
        ("app-a", "demoTest", "test", "Dev One", "1001"),
        ("app-b", "demoTest", "test", "Dev Three", "1002"),
        ("app-a", "demoDev", "dev", "Dev Two", "1003"),
    ]
    for pipeline, env, branch, who, build_id in demo:
        intake(db, {
            "externalKey": f"plan-{build_id}:job-1:task-1",
            "pipeline": pipeline, "repo": f"ORG/{pipeline}", "buildId": build_id,
            "runUrl": f"https://azuredevops.example/_build/results?buildId={build_id}",
            "branch": branch, "environment": env, "triggeredBy": who,
            "triggeredByEmail": f"{who.split()[0].lower()}@example.com",
            "payload": _demo_payload(pipeline), "callback": {},
        })
    log.info("seeded %d demo runs", len(demo))


def seed(db):
    """First-run data.

    The built-in roles are seeded unconditionally — they are the vocabulary of
    administration, not demo data, and an install without them has nobody who can
    grant anything.

    SEED_DEMO is the switch for everything else: off means no demo roles, no
    policies, no users and no builds, which is the starting point for configuring
    a real system by hand.
    """
    _seed_system_roles(db)          # always — nothing can be administered without them
    from .i18n_seed import seed_i18n
    seed_i18n(db)                    # always — the console needs its strings
    if settings.SEED_DEMO:
        _seed_demo_roles(db)        # roles first — users and policies reference them
        _seed_users(db)
        _seed_policies(db)
        _seed_runs(db)
    else:
        log.info("SEED_DEMO=false — starting empty (built-in roles only)")
    _bootstrap_admin(db)
