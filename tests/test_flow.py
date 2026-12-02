"""The gate itself: stages clear in order, quorums hold, one callback per run."""
import pytest
from conftest import (R_APPROVER_ADMIN, R_LEAD, R_REL, R_SEC, R_USER_ADMIN,
                      check_body, make_policy,
                      make_user)

from app.models import (ACTIVE, APPROVED, CB_MOCKED, EXPIRED, PENDING,
                        REJECTED, SKIPPED, WAITING)
from app.service import (cancel_run, can_act, cast_vote, expire_stale, intake,
                         is_actionable, queue_position)
from app.util import utcnow

THREE_STAGES = [("Team lead", R_LEAD, 1), ("Security", R_SEC, 2), ("Release", R_REL, 1)]


@pytest.fixture
def gated(db):
    """A build admitted under the 3-stage policy, plus the people who can clear it."""
    make_policy(db, "std", THREE_STAGES, environment="demoTest", priority=10)
    run = intake(db, check_body())
    return {
        "run": run,
        "lead": make_user(db, "lead", [R_LEAD]),
        "sec1": make_user(db, "sec1", [R_SEC]),
        "sec2": make_user(db, "sec2", [R_SEC]),
        "rel": make_user(db, "rel", [R_REL]),
        "useradmin": make_user(db, "useradmin", [R_USER_ADMIN]),
        "operator": make_user(db, "operator", [R_APPROVER_ADMIN]),
    }


# ---- intake ----------------------------------------------------------------
def test_intake_expands_the_policy_into_stages(gated):
    run = gated["run"]
    assert run.policy_key == "std"
    assert [s.name for s in run.stages] == ["Team lead", "Security", "Release"]
    assert [s.status for s in run.stages] == [ACTIVE, WAITING, WAITING]


def test_intake_is_idempotent_and_keeps_progress(db, gated):
    run, lead = gated["run"], gated["lead"]
    cast_vote(db, run, lead, True, "")
    assert run.stages[1].status == ACTIVE

    again = intake(db, check_body(buildId="1002"))
    assert again.id == run.id
    assert again.stages[0].status == APPROVED      # progress survived the retry
    assert again.stages[1].status == ACTIVE
    assert again.build_id == "1002"                # but the detail refreshed


def test_intake_never_reopens_a_decided_run(db, gated):
    run = gated["run"]
    cast_vote(db, run, gated["lead"], False, "no")
    assert run.status == REJECTED

    again = intake(db, check_body())
    assert again.id == run.id and again.status == REJECTED


def test_stages_snapshot_so_policy_edits_do_not_rewrite_history(db, gated):
    """A run keeps the stages it was admitted with, whatever the policy becomes."""
    run = gated["run"]
    policy = run.stages[0].run.policy_id
    from app.models import ApprovalPolicy
    live = db.get(ApprovalPolicy, policy)
    live.stages.clear()
    db.commit()

    db.refresh(run)
    assert len(run.stages) == 3


# ---- quorum and ordering ---------------------------------------------------
def test_single_approval_clears_a_min_one_stage(db, gated):
    run, lead = gated["run"], gated["lead"]
    ok, msg = cast_vote(db, run, lead, True, "looks good")
    assert ok
    assert run.stages[0].status == APPROVED
    assert run.stages[1].status == ACTIVE          # advanced to Security


def test_quorum_stage_needs_both_approvals(db, gated):
    run = gated["run"]
    cast_vote(db, run, gated["lead"], True, "")

    ok, msg = cast_vote(db, run, gated["sec1"], True, "")
    assert ok and "needs 1 more" in msg
    assert run.stages[1].status == ACTIVE          # still open — quorum not met
    assert run.stages[2].status == WAITING

    ok, _ = cast_vote(db, run, gated["sec2"], True, "")
    assert ok
    assert run.stages[1].status == APPROVED
    assert run.stages[2].status == ACTIVE


def test_a_person_votes_once_per_stage(db, gated):
    run = gated["run"]
    cast_vote(db, run, gated["lead"], True, "")
    cast_vote(db, run, gated["sec1"], True, "")

    ok, msg = cast_vote(db, run, gated["sec1"], True, "again")
    assert not ok and "already voted" in msg
    assert len(run.stages[1].approvals()) == 1


def test_out_of_group_approver_is_refused(db, gated):
    """The release manager cannot clear the security stage."""
    run = gated["run"]
    cast_vote(db, run, gated["lead"], True, "")
    ok, msg = cast_vote(db, run, gated["rel"], True, "")
    assert not ok and R_SEC in msg


def test_managing_identity_does_not_make_you_an_approver(db, gated):
    """Separation of duties: administering users grants NO approval power.

    This is the inverse of how the service used to behave — an admin was a member
    of every group and could clear any stage — and it is the whole point of
    permissions being separate from stage membership.
    """
    run = gated["run"]
    ok, msg = cast_vote(db, run, gated["useradmin"], True, "")
    assert not ok
    assert run.stages[0].status == ACTIVE          # still open, nothing was cleared
    assert "do not hold" in msg or "not allow" in msg


def test_queue_operator_cannot_clear_a_stage_either(db, gated):
    """The approver-admin unsticks runs; it does not get to approve them."""
    run = gated["run"]
    ok, _ = cast_vote(db, run, gated["operator"], True, "")
    assert not ok and run.stages[0].status == ACTIVE


def test_requester_cannot_approve_their_own_build(db):
    make_policy(db, "std", [("Team lead", R_LEAD, 1)], environment="demoTest",
                priority=10)
    run = intake(db, check_body(triggered_by="Team Lead"))
    lead = make_user(db, "lead", [R_LEAD], display="Team Lead")
    ok, msg = cast_vote(db, run, lead, True, "")
    assert not ok and "triggered this build" in msg


def test_separation_of_duties_can_be_switched_off(db):
    make_policy(db, "std", [("Team lead", R_LEAD, 1)], environment="demoTest",
                priority=10, requester_cannot_approve=False)
    run = intake(db, check_body(triggered_by="Team Lead"))
    lead = make_user(db, "lead", [R_LEAD], display="Team Lead")
    ok, _ = cast_vote(db, run, lead, True, "")
    assert ok


# ---- completion ------------------------------------------------------------
def test_all_stages_cleared_approves_the_run_and_reports_once(db, gated):
    run = gated["run"]
    cast_vote(db, run, gated["lead"], True, "")
    cast_vote(db, run, gated["sec1"], True, "")
    cast_vote(db, run, gated["sec2"], True, "")
    ok, msg = cast_vote(db, run, gated["rel"], True, "ship it")

    assert ok and run.status == APPROVED
    assert all(s.status == APPROVED for s in run.stages)
    assert run.callback_state == CB_MOCKED          # ADO_MOCK=true in tests
    assert run.callback_attempts == 1


def test_rejection_ends_the_run_and_skips_the_rest(db, gated):
    run = gated["run"]
    cast_vote(db, run, gated["lead"], True, "")
    ok, msg = cast_vote(db, run, gated["sec1"], False, "vulnerable dependency")

    assert ok and run.status == REJECTED
    assert run.stages[0].status == APPROVED
    assert run.stages[1].status == REJECTED
    assert run.stages[2].status == SKIPPED
    assert run.callback_attempts == 1               # failure reported exactly once


def test_no_further_votes_after_completion(db, gated):
    run = gated["run"]
    cast_vote(db, run, gated["lead"], False, "")
    ok, msg = cast_vote(db, run, gated["sec1"], True, "")
    assert not ok and "already rejected" in msg


def test_operator_cancel_fails_the_gate(db, gated):
    run = gated["run"]
    ok, _ = cancel_run(db, run, gated["operator"], "release window closed")
    assert ok and run.status == "canceled"
    assert all(s.status in (SKIPPED,) for s in run.stages)
    assert run.callback_attempts == 1


def test_a_policy_with_no_stages_passes_straight_through(db):
    make_policy(db, "open-gate", [], environment="demoTest", priority=10)
    run = intake(db, check_body())
    assert run.status == APPROVED and run.stages == []
    assert run.callback_attempts == 1


# ---- expiry ----------------------------------------------------------------
def test_expired_run_fails_the_gate(db, gated):
    run = gated["run"]
    run.expires_at = utcnow().replace(year=2000)
    db.commit()

    assert expire_stale(db) == 1
    db.refresh(run)
    assert run.status == EXPIRED
    assert run.callback_attempts == 1


# ---- queue -----------------------------------------------------------------
def test_fifo_blocks_all_but_the_head_of_an_environment(db, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "QUEUE_MODE", "fifo")
    make_policy(db, "std", [("Team lead", R_LEAD, 1)], environment="demoTest",
                priority=10)
    lead = make_user(db, "lead", [R_LEAD])

    first = intake(db, check_body(key="plan-1:job:task"))
    second = intake(db, check_body(key="plan-2:job:task"))

    assert queue_position(db, first) == 1 and queue_position(db, second) == 2
    assert is_actionable(db, first) and not is_actionable(db, second)

    ok, msg = cast_vote(db, second, lead, True, "")
    assert not ok and "Queued behind" in msg

    cast_vote(db, first, lead, True, "")
    db.refresh(second)
    assert is_actionable(db, second)


def test_parallel_mode_lets_any_pending_run_proceed(db):
    make_policy(db, "std", [("Team lead", R_LEAD, 1)], environment="demoTest",
                priority=10)
    lead = make_user(db, "lead", [R_LEAD])
    intake(db, check_body(key="plan-1:job:task"))
    second = intake(db, check_body(key="plan-2:job:task"))

    allowed, _, _ = can_act(db, second, lead)
    assert allowed
