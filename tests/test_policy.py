"""Which policy claims a build — priority, specificity, explicit key, no match."""
from conftest import R_APPROVER_ADMIN, R_LEAD, R_SEC, make_policy

from app.models import PENDING
from app.policy import match_policy
from app.service import intake

STAGE = [("Only stage", R_LEAD, 1)]


def test_exact_match_beats_catch_all(db):
    make_policy(db, "catch-all", STAGE, priority=0)
    make_policy(db, "test-env", STAGE, environment="demoTest", priority=10)
    got = match_policy(db, "app-a", "demoTest", "test")
    assert got.key == "test-env"


def test_specificity_breaks_a_priority_tie(db):
    """Same priority: the policy pinning more fields wins, with no hand-tuning."""
    make_policy(db, "env-only", STAGE, environment="demoTest", priority=5)
    make_policy(db, "env-and-pipeline", STAGE, pipeline="app-a",
                environment="demoTest", priority=5)
    got = match_policy(db, "app-a", "demoTest", "test")
    assert got.key == "env-and-pipeline"


def test_glob_patterns(db):
    make_policy(db, "prefix", STAGE, pipeline="app-*", priority=1)
    assert match_policy(db, "app-b", "any", "any").key == "prefix"
    assert match_policy(db, "other", "any", "any") is None


def test_branch_is_part_of_matching(db):
    make_policy(db, "test-branch", STAGE, environment="demoTest",
                branch="test", priority=5)
    assert match_policy(db, "app-a", "demoTest", "test") is not None
    assert match_policy(db, "app-a", "demoTest", "feature/x") is None


def test_disabled_policy_is_ignored(db):
    policy = make_policy(db, "off", STAGE, environment="demoTest", priority=99)
    policy.enabled = False
    db.commit()
    assert match_policy(db, "app-a", "demoTest", "test") is None


def test_explicit_policy_key_skips_matching(db):
    make_policy(db, "would-match", STAGE, environment="demoTest", priority=99)
    make_policy(db, "pinned", STAGE, environment="somewhere-else")
    assert match_policy(db, "app-a", "demoTest", "test", "pinned").key == "pinned"


def test_unmatched_build_is_held_for_an_admin(db):
    """Default NO_POLICY_BEHAVIOR=hold: never auto-pass a gate by accident."""
    from conftest import check_body
    run = intake(db, check_body())
    assert run.status == PENDING
    assert len(run.stages) == 1
    assert run.stages[0].approver_role == R_APPROVER_ADMIN
    assert run.policy_key == ""
