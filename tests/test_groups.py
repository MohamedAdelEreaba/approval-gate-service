"""How a stage's approver role binds to the roles a user holds.

The binding is by NAME only — nothing is registered or validated in advance — so the
comparison rules are load-bearing and worth pinning down.
"""
import pytest
from conftest import R_USER_ADMIN, R_SEC, check_body, make_policy, make_user

from app.models import Role, User, UserRole
from app.service import can_act, cast_vote, intake


def user_with(roles):
    """A transient user holding the given roles (keys normalized, as login does).

    Built in memory (no DB) by attaching Role/UserRole objects to the
    relationship, exactly how the ORM would present a persisted user."""
    user = User(username="u", display_name="U")
    for raw in roles:
        key = raw.strip().strip("/").lower()
        user.role_assignments.append(UserRole(role=Role(key=key, name=key),
                                              source="local"))
    return user


@pytest.mark.parametrize("claim,stage_group,expected", [
    (["security-review"], "security-review", True),
    (["Security-Review"], "security-review", True),           # case-insensitive
    (["security-review"], "SECURITY-REVIEW", True),
    (["/security-review"], "security-review", True),          # leading slash ignored
    (["/Demo/security-review"], "security-review", True),    # leaf segment matches
    (["/Demo/security-review"], "Demo/security-review", True),   # full path matches
    (["security-review"], "/security-review/", True),
    (["release-leads"], "security-review", False),
    (["security-review"], "security-reviews", False),         # near miss is a miss
    (["security-review"], "security review", False),          # space != hyphen
    ([], "security-review", False),
    (["security-review"], "", False),                         # empty never matches
])
def test_group_name_matching(claim, stage_group, expected):
    assert user_with(claim).holds_role(stage_group) is expected


def test_no_role_is_a_member_of_everything(db):
    """A typo'd role now fails loudly for EVERYONE, including administrators.

    The service used to let an admin sail through a misspelled stage, so a broken
    policy looked fine to whoever wrote it while every real approver was locked
    out. With no administrative override there is no one for whom it silently
    works.
    """
    from conftest import R_USER_ADMIN
    useradmin = make_user(db, "a", [R_USER_ADMIN])
    assert useradmin.holds_role("securty-reveiw") is False
    assert useradmin.holds_role(R_SEC) is False


def test_typo_in_the_group_leaves_a_stage_nobody_can_clear(db):
    make_policy(db, "typo", [("Security review", "securty-reveiw", 1)],
                environment="demoTest", priority=10)
    run = intake(db, check_body())
    reviewer = make_user(db, "sec-member", [R_SEC])

    allowed, reason, _ = can_act(db, run, reviewer)
    assert not allowed
    assert "securty-reveiw" in reason        # the reason names the group, so it's debuggable

    ok, msg = cast_vote(db, run, reviewer, True, "")
    assert not ok


def test_full_path_claim_clears_a_leaf_named_stage(db):
    """Keycloak's 'Full group path ON' setting must not break existing policies."""
    make_policy(db, "std", [("Security review", "security-review", 1)],
                environment="demoTest", priority=10)
    run = intake(db, check_body())
    reviewer = make_user(db, "sec-reviewer", ["demo/security-review"])

    ok, _ = cast_vote(db, run, reviewer, True, "")
    assert ok
    assert run.status == "approved"
