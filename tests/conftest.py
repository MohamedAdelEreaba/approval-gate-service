"""Test environment.

Settings are read from the environment at import time, so everything must be set
before the first `app.*` import — hence the os.environ block at module top.
"""
import os
import pathlib
import sys
import tempfile

# Must precede any app import.
_TMP = tempfile.mkdtemp(prefix="approval-gate-tests-")
os.environ.update(
    DATABASE_URL=f"sqlite:///{pathlib.Path(_TMP, 'test.db').as_posix()}",
    SECRET_KEY="test-secret",
    AUTH_MODE="local",
    ADO_MOCK="true",              # per-test override where a real call is asserted
    QUEUE_MODE="parallel",
    NO_POLICY_BEHAVIOR="hold",
    # On, so the `client` fixture gets the demo policies and local accounts the
    # HTTP tests are written against. The fixture then empties the queue, because
    # those tests assert on runs they push themselves.
    SEED_DEMO="true",
    INTAKE_TOKEN="test-token",
    APPROVAL_TTL_HOURS="72",
    ENVIRONMENTS="demoDev,demoTest",
)

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import delete  # noqa: E402

from app import permissions as perms  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (SRC_LOCAL, ApprovalPolicy, ApprovalRun,  # noqa: E402
                        PolicyStage, User)
from app.rbac import assign_role, ensure_role_seed  # noqa: E402
from app.security import hash_password  # noqa: E402

# Built-in roles (seeded unconditionally).
R_USER_ADMIN = perms.R_USER_ADMIN          # users, groups, roles
R_POLICY_ADMIN = perms.R_POLICY_ADMIN      # policies only
R_APPROVER_ADMIN = perms.R_APPROVER_ADMIN  # queue operations
R_AUDITOR = perms.R_AUDITOR                # read-only everything

# Demo approver roles.
R_LEAD = "demo-approvers-teamlead"
R_SEC = "demo-approvers-security"
R_REL = "demo-approvers-releasemgr"
R_DEV = "demo-approvers-dev"

_SYSTEM_PERMS = {key: permissions for key, _n, _d, permissions in perms.SYSTEM_ROLES}


@pytest.fixture(autouse=True)
def fresh_db():
    """A clean schema for every test — these are all state-machine tests."""
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client():
    """App with the demo roles, policies and accounts, but an empty queue."""
    with TestClient(app) as c:
        session = SessionLocal()
        try:
            session.execute(delete(ApprovalRun))
            session.commit()
        finally:
            session.close()
        yield c


# ---- builders --------------------------------------------------------------
def make_role(db, key, *, permissions=None, is_system=False):
    """Create (or fetch) a role. Well-known keys carry their canonical permissions
    so a test can just name `R_POLICY_ADMIN` and get the real thing."""
    if permissions is None:
        permissions = _SYSTEM_PERMS.get(key, perms.APPROVER_PRESET)
        is_system = is_system or key in _SYSTEM_PERMS
    return ensure_role_seed(db, key, name=key, permissions=permissions,
                            is_system=is_system)


def make_user(db, username, roles=(), display=None, email=""):
    """Create a local user holding the given roles (by key)."""
    user = User(username=username, password_hash=hash_password(username),
                display_name=display or username.title(), email=email,
                auth_source=SRC_LOCAL, is_active=True)
    db.add(user)
    db.flush()
    for key in roles:
        assign_role(db, user, make_role(db, key), source=SRC_LOCAL, added_by="test")
    db.commit()
    db.refresh(user)
    return user


def make_policy(db, key, stages, pipeline="*", environment="*", branch="*",
                priority=0, requester_cannot_approve=True, ttl_hours=None,
                **window):
    """stages: list of (name, role_key, min_approvals). Extra kwargs (window_*)
    set the approval-window fields."""
    policy = ApprovalPolicy(
        key=key, name=key, pipeline_pattern=pipeline, environment_pattern=environment,
        branch_pattern=branch, priority=priority, enabled=True,
        requester_cannot_approve=requester_cannot_approve, ttl_hours=ttl_hours,
        **window)
    for i, (name, role, minimum) in enumerate(stages, start=1):
        policy.stages.append(PolicyStage(order_index=i, name=name,
                                         approver_role=role, min_approvals=minimum))
    db.add(policy)
    db.commit()
    db.refresh(policy)
    return policy


def check_body(key="plan-1:job-1:task-1", pipeline="app-a",
               environment="demoTest", branch="test",
               triggered_by="Dev One", callback=None, **extra):
    body = {
        "externalKey": key, "pipeline": pipeline, "repo": f"ORG/{pipeline}",
        "buildId": "1001", "runUrl": "https://example/build/1001",
        "branch": branch, "environment": environment, "triggeredBy": triggered_by,
        "triggeredByEmail": "", "policyKey": "",
        "payload": {"services": [], "workItems": [], "pr": {}, "commits": []},
        "callback": callback if callback is not None else {
            "planUrl": "http://ado.invalid/plan", "projectId": "PROJ", "hubName": "build",
            "planId": "plan-1", "jobId": "job-1", "taskInstanceId": "task-1",
        },
    }
    body.update(extra)
    return body
