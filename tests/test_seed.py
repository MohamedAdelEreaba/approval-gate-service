"""Starting clean: SEED_DEMO is the single switch, and an empty install is reachable."""
from sqlalchemy import func, select

from app.config import settings
from app import permissions as perms
from app.models import ApprovalPolicy, ApprovalRun, Role, User
from app.security import verify_password
from app.seed import seed


def _counts(db):
    return {
        "users": db.execute(select(func.count(User.id))).scalar_one(),
        "policies": db.execute(select(func.count(ApprovalPolicy.id))).scalar_one(),
        "runs": db.execute(select(func.count(ApprovalRun.id))).scalar_one(),
    }


def _roles(db):
    return db.execute(select(func.count(Role.id))).scalar_one()


def test_seed_demo_off_leaves_everything_empty(db, monkeypatch):
    """No policies, no users, no builds — the starting point for manual setup.

    The built-in roles are the one exception: they are the vocabulary of
    administration, so an install without them has nobody who could grant
    anything.
    """
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(settings, "BOOTSTRAP_ADMIN_USER", "")
    seed(db)
    assert _counts(db) == {"users": 0, "policies": 0, "runs": 0}
    assert _roles(db) == len(perms.SYSTEM_ROLES)


def test_built_in_roles_carry_their_intended_permissions(db, monkeypatch):
    """The four built-ins are the separation-of-duties contract, so pin it."""
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(settings, "BOOTSTRAP_ADMIN_USER", "")
    seed(db)
    by_key = {r.key: set(r.permissions) for r in db.execute(select(Role)).scalars()}

    # The user administrator manages identity plus interface content (translations),
    # system settings and backups — the console-admin surface — nothing operational.
    assert by_key[perms.R_USER_ADMIN] == {perms.USER_MANAGE, perms.ROLE_MANAGE,
                                          perms.GROUP_MANAGE, perms.I18N_MANAGE,
                                          perms.SETTINGS_MANAGE, perms.SYSTEM_BACKUP}
    # The policy administrator manages policies and nothing else.
    assert by_key[perms.R_POLICY_ADMIN] == {perms.POLICY_MANAGE}
    # Neither of them can approve, cancel or even see the queue.
    for key in (perms.R_USER_ADMIN, perms.R_POLICY_ADMIN):
        assert perms.RUN_APPROVE not in by_key[key]
        assert perms.QUEUE_VIEW not in by_key[key]
    # The auditor sees everything and can do nothing.
    auditor = by_key[perms.R_AUDITOR]
    assert {perms.QUEUE_VIEW, perms.RUN_VIEW_ALL, perms.AUDIT_VIEW,
            perms.DASHBOARD_VIEW} <= auditor
    assert not ({perms.RUN_APPROVE, perms.RUN_CANCEL, perms.RUN_RETRY_ANY,
                 perms.POLICY_MANAGE, perms.USER_MANAGE} & auditor)
    # The approver admin unsticks the queue but never clears a stage.
    op = by_key[perms.R_APPROVER_ADMIN]
    assert {perms.RUN_CANCEL, perms.RUN_RETRY_ANY, perms.RUN_VIEW_ALL} <= op
    assert perms.RUN_APPROVE not in op


def test_seed_demo_on_populates_everything(db, monkeypatch):
    monkeypatch.setattr(settings, "SEED_DEMO", True)
    seed(db)
    counts = _counts(db)
    assert counts["policies"] == 3
    assert counts["runs"] == 3
    assert counts["users"] == 10        # incl. policyadmin, queueadmin, auditor


def test_bootstrap_admin_gives_an_empty_install_one_way_in(db, monkeypatch):
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(settings, "BOOTSTRAP_ADMIN_USER", "root")
    monkeypatch.setattr(settings, "BOOTSTRAP_ADMIN_PASSWORD", "s3cret")
    seed(db)

    users = db.execute(select(User)).scalars().all()
    assert len(users) == 1
    root = users[0]
    # Identity administration only — enough to create every other role and hand
    # it out, and deliberately NOT an approver.
    assert root.has(perms.USER_MANAGE, perms.ROLE_MANAGE)
    assert not root.has(perms.RUN_APPROVE, perms.POLICY_MANAGE)
    assert root.role_list() == [settings.ADMIN_ROLE]
    assert verify_password("s3cret", root.password_hash)


def test_bootstrap_admin_does_not_fire_when_users_exist(db, monkeypatch):
    """It is a first-run escape hatch, not a back door into a live install."""
    monkeypatch.setattr(settings, "SEED_DEMO", True)
    seed(db)
    before = _counts(db)["users"]

    monkeypatch.setattr(settings, "BOOTSTRAP_ADMIN_USER", "root")
    monkeypatch.setattr(settings, "BOOTSTRAP_ADMIN_PASSWORD", "s3cret")
    seed(db)

    assert _counts(db)["users"] == before
    assert db.execute(select(User).where(User.username == "root")).scalar_one_or_none() is None


def test_bootstrap_admin_is_ignored_in_keycloak_mode(db, monkeypatch):
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(settings, "AUTH_MODE", "keycloak")
    monkeypatch.setattr(settings, "BOOTSTRAP_ADMIN_USER", "root")
    monkeypatch.setattr(settings, "BOOTSTRAP_ADMIN_PASSWORD", "s3cret")
    seed(db)
    assert _counts(db)["users"] == 0
