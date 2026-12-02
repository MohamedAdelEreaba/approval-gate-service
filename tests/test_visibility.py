"""Policy-scoped visibility + the admin / superadmin split."""
from conftest import (R_APPROVER_ADMIN, R_AUDITOR,R_USER_ADMIN, R_LEAD, R_POLICY_ADMIN, R_REL, R_SEC, check_body,
                      make_policy, make_user)

from app.service import can_view, count_runs, intake, list_runs, visible_run_ids

THREE = [("Team lead", R_LEAD, 1), ("Security", R_SEC, 2), ("Release", R_REL, 1)]


def _run(db, key="p:j:t", triggered_by="Dev One", env="demoTest"):
    make_policy(db, "std", THREE, environment="demoTest", priority=10)
    return intake(db, check_body(key=key, environment=env, triggered_by=triggered_by))


# ---- can_view --------------------------------------------------------------
def test_member_of_a_stage_group_can_view(db):
    run = _run(db)
    lead = make_user(db, "lead", [R_LEAD])
    sec = make_user(db, "sec", [R_SEC])
    rel = make_user(db, "rel", [R_REL])
    for u in (lead, sec, rel):
        assert can_view(db, run, u) is True      # each is on some stage of this run


def test_unrelated_approver_cannot_view(db):
    run = _run(db)
    outsider = make_user(db, "dev", ["demo-approvers-dev"])   # not on any stage
    assert can_view(db, run, outsider) is False


def test_pure_viewer_cannot_view(db):
    run = _run(db)
    viewer = make_user(db, "v", [])
    assert can_view(db, run, viewer) is False


def test_requester_can_view_even_without_a_group(db):
    run = _run(db, triggered_by="Casey")
    casey = make_user(db, "casey", [], display="Casey")       # triggered it
    assert can_view(db, run, casey) is True


def test_only_run_view_all_lifts_the_scoping(db):
    run = _run(db)
    observer = make_user(db, "o", [R_APPROVER_ADMIN])  # holds run.view_all
    auditor = make_user(db, "aud", [R_AUDITOR])        # holds run.view_all
    policy_admin = make_user(db, "a", [R_POLICY_ADMIN])
    user_admin = make_user(db, "s", [R_USER_ADMIN])

    assert can_view(db, run, observer) is True
    assert can_view(db, run, auditor) is True
    # Managing policies or users grants no visibility at all — they are scoped
    # like anyone else, and hold no role on this run's stages.
    assert can_view(db, run, policy_admin) is False
    assert can_view(db, run, user_admin) is False


# ---- scoped listing --------------------------------------------------------
def test_listing_and_counts_are_scoped(db):
    make_policy(db, "test", THREE, environment="demoTest", priority=10)
    make_policy(db, "dev", [("Dev gate", "demo-approvers-dev", 1)],
                environment="demoDev", branch="dev", priority=10)
    intake(db, check_body(key="t1:j:t", environment="demoTest"))
    intake(db, check_body(key="t2:j:t", environment="demoTest"))
    intake(db, check_body(key="d1:j:t", environment="demoDev", branch="dev"))

    lead = make_user(db, "lead", [R_LEAD])       # on the test policy's stage 1
    dev = make_user(db, "dev", ["demo-approvers-dev"])
    observer = make_user(db, "o", [R_APPROVER_ADMIN])   # run.view_all — sees all
    user_admin = make_user(db, "s", [R_USER_ADMIN])     # identity only

    assert count_runs(db, status="all", user=lead) == 2      # only the test runs
    assert count_runs(db, status="all", user=dev) == 1       # only the dev run
    assert count_runs(db, status="all", user=observer) == 3  # everything
    assert visible_run_ids(db, observer) is None             # None == unrestricted
    assert count_runs(db, status="all", user=user_admin) == 0   # scoped, no roles

    lead_ids = {r.id for r in list_runs(db, status="all", user=lead)}
    dev_ids = {r.id for r in list_runs(db, status="all", user=dev)}
    assert lead_ids.isdisjoint(dev_ids)


def test_a_cleared_stage_still_keeps_the_run_visible(db):
    """A team lead sees a run through all its stages, not just while stage 1 is open."""
    from app.service import cast_vote
    run = _run(db)
    lead = make_user(db, "lead", [R_LEAD])
    cast_vote(db, run, lead, True, "")           # clears stage 1; now on Security
    assert run.active_stage().name == "Security"
    assert can_view(db, run, lead) is True        # still visible to the team lead