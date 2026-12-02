"""Run lifecycle: intake → stages → votes → callback.

All state transitions live here so the route handlers stay thin and there is one
place to reason about the rules:

  * a run is created from one Azure DevOps check call and is idempotent on
    `external_key` (the pipeline may retry);
  * its stages are cleared in order, each needing `min_approvals` votes from
    holders of that stage's role;
  * the first rejection ends the whole run;
  * Azure DevOps hears from us exactly once per run, when it ends — and if that
    delivery fails, the decision is still recorded and the callback is retryable.
"""
import hashlib
import json
from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from . import audit, notify, settings_store
from .freeze import active_freeze
from .gates import send_custom, send_decision
from .config import settings
from .crypto import decrypt_callback, decrypt_callback_config, encrypt_callback
from .delegation import (can_approve_effective, delegator_for_role,
                         holds_role_effective)
from .models import (ACTIVE, APPROVED, CANCELED, CB_FAILED, CB_MOCKED, CB_NONE,
                     CB_SENT, EXPIRED, PENDING, REJECTED, SKIPPED, WAITING,
                     ApprovalRun, Decision, RunStage)
from .permissions import RUN_APPROVE
from .policy import (AUTO_APPROVE, REJECT, auto_approve_reason,
                     fallback_stage_specs, match_policy,
                     stage_specs)
from .security import voter_key
from .util import group_keys, utcnow
from .window import is_open as window_open


class IntakeRejected(Exception):
    """Intake refused — surfaced to the pipeline as a 4xx so it fails loudly."""


def _run_context(run, approved: bool) -> dict:
    """The values a custom callback template can reference ($externalKey, $status …).
    Booleans render lowercase so they drop straight into a JSON payload template."""
    return {
        "externalKey": run.external_key or "", "runId": run.id,
        "status": run.status, "result": "approved" if approved else "rejected",
        "approved": "true" if approved else "false",
        "buildId": run.build_id or "", "pipeline": run.pipeline or "",
        "repo": run.repo or "", "branch": run.branch or "",
        "environment": run.environment or "", "policyKey": run.policy_key or "",
        "runUrl": run.run_url or "", "triggeredBy": run.triggered_by or "",
    }


def _payload_hash(payload) -> str:
    """Stable hash of a build's payload, to detect a changed re-submission."""
    try:
        blob = json.dumps(payload or {}, sort_keys=True, ensure_ascii=False, default=str)
    except TypeError:
        blob = str(payload)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _maybe_reapprove_on_change(db, run, data) -> None:
    """A still-pending run re-submitted with a changed payload: clear the approvals
    collected so far and re-open its stages. Nobody's sign-off should silently carry
    over to a build that changed under them. Gated by the `reapproval.on_change`
    setting; a no-op if nothing was approved yet."""
    if not run.is_open() or not settings_store.get(db, "reapproval.on_change"):
        return
    new_hash = _payload_hash(run.payload)
    if new_hash == (run.payload_hash or ""):
        return
    had_progress = any(s.decisions for s in run.stages) \
        or any(s.status == APPROVED for s in run.stages)
    run.payload_hash = new_hash
    if not had_progress:
        return
    for s in run.stages:
        for d in list(s.decisions):
            db.delete(d)
        s.status = WAITING
        s.activated_at = None
        s.completed_at = None
    first = min(run.stages, key=lambda s: s.order_index, default=None)
    if first is not None:
        first.status = ACTIVE
        first.activated_at = utcnow()
    run.reapproved_count = (run.reapproved_count or 0) + 1
    db.flush()
    audit.record(db, "run.rechecked", target=f"run:{run.id}",
                 summary=f"payload changed — re-opened {run.pipeline} #{run.build_id}",
                 detail={"reapprovedCount": run.reapproved_count})
    notify.dispatch(db, "rechecked", run, first)


# ---------------------------------------------------------------- housekeeping
def expire_stale(db) -> int:
    """Time out pending runs past their TTL and fail their gate.

    Called on the read paths (dashboard/list), which is enough for a console —
    there is no separate scheduler to keep alive.
    """
    stale = db.execute(
        select(ApprovalRun).where(
            ApprovalRun.status == PENDING,
            ApprovalRun.expires_at.is_not(None),
            ApprovalRun.expires_at < utcnow(),
        )
    ).scalars().all()
    for run in stale:
        _finish(db, run, approved=False, new_status=EXPIRED)
    return len(stale)


# ---------------------------------------------------------------------- queue
def _pending_in_env(db, environment):
    return db.execute(
        select(ApprovalRun)
        .where(ApprovalRun.status == PENDING, ApprovalRun.environment == environment)
        .order_by(ApprovalRun.requested_at.asc(), ApprovalRun.id.asc())
    ).scalars().all()


def queue_positions(db, environment) -> dict[int, int]:
    """run_id → 1-based position among pending runs in `environment`.

    Computed once per environment so a page of N runs doesn't issue N queries.
    """
    return {run.id: i for i, run in enumerate(_pending_in_env(db, environment), start=1)}


def queue_position(db, run) -> int:
    if run.status != PENDING:
        return 0
    return queue_positions(db, run.environment).get(run.id, 0)


def is_actionable(db, run, position=None) -> bool:
    """Can this run be voted on right now?

    parallel: any pending run.
    fifo:     only the head of its environment's queue (serialized deploys).
    """
    if run.status != PENDING:
        return False
    if settings.QUEUE_MODE != "fifo":
        return True
    pos = queue_position(db, run) if position is None else position
    return pos == 1


# --------------------------------------------------------------------- intake
def _stage_specs_for(db, data) -> tuple[object, list[dict]]:
    """Resolve the policy for a build and flatten it into stage specs."""
    policy = match_policy(db, data.get("pipeline", ""), data.get("environment", ""),
                          data.get("branch", ""), data.get("policyKey", ""))
    if policy:
        return policy, stage_specs(policy)

    behavior = settings.NO_POLICY_BEHAVIOR
    if behavior == REJECT:
        raise IntakeRejected(
            f"No approval policy matches pipeline={data.get('pipeline')!r} "
            f"environment={data.get('environment')!r} branch={data.get('branch')!r}.")
    if behavior == AUTO_APPROVE:
        return None, []
    return None, fallback_stage_specs()          # HOLD (default)


def _replace_stages(db, run, specs):
    run.stages.clear()
    db.flush()
    for spec in specs:
        run.stages.append(RunStage(status=WAITING, **spec))
    db.flush()


def _activate_first(db, run):
    """Open stage 1 for voting, or finish the run when a policy has no stages."""
    if not run.stages:
        _finish(db, run, approved=True, detail="no approval stages required")
        return
    first = run.stages[0]
    first.status = ACTIVE
    first.activated_at = utcnow()


def intake(db, data: dict) -> ApprovalRun:
    """Create or refresh the run for an Azure DevOps check call.

    Idempotent on `external_key`: a retry refreshes the build detail but never
    resets progress, and never reopens a run that has already been decided.
    """
    key = (data.get("externalKey") or "").strip()
    if not key:
        raise IntakeRejected("externalKey is required and must not be empty.")

    run = db.execute(
        select(ApprovalRun).where(ApprovalRun.external_key == key)
    ).scalar_one_or_none()

    if run and not run.is_open():
        return run                                # already decided — say so, unchanged

    created = run is None
    if created:
        run = ApprovalRun(external_key=key, requested_at=utcnow())
        db.add(run)

    # Build context is always refreshed — a retry may carry a better payload.
    run.pipeline = data.get("pipeline", "") or ""
    run.repo = data.get("repo", "") or ""
    run.build_id = str(data.get("buildId", "") or "")
    run.run_url = data.get("runUrl", "") or ""
    run.branch = data.get("branch", "") or ""
    run.environment = data.get("environment", "") or ""
    run.triggered_by = data.get("triggeredBy", "") or ""
    run.triggered_by_email = data.get("triggeredByEmail", "") or ""
    run.payload = data.get("payload", {}) or {}
    # Encrypt the callback bearer token before it touches the database.
    run.callback = encrypt_callback(data.get("callback", {}) or {})

    if created:
        policy, specs = _stage_specs_for(db, data)
        run.policy_id = policy.id if policy else None
        run.policy_key = policy.key if policy else ""
        run.policy_name = (policy.name or policy.key) if policy else "(no policy matched)"
        run.requester_cannot_approve = bool(policy.requester_cannot_approve) if policy else True
        if policy:
            run.window_enabled = bool(policy.window_enabled)
            run.window_days = policy.window_days or ""
            run.window_start = policy.window_start or ""
            run.window_end = policy.window_end or ""
            run.window_tz = policy.window_tz or "UTC"
            run.escalate_hours = policy.escalate_hours or 0
            run.escalate_role = policy.escalate_role or ""
            # Callback reporting is snapshotted too, so editing the policy never
            # redirects an in-flight build's gate report.
            run.callback_mode = policy.callback_mode or "build"
            run.callback_config = policy.callback_config or {}
        # SLA target: the policy's own, else the global default (0 = no SLA).
        run.sla_hours = ((policy.sla_hours if policy and policy.sla_hours else 0)
                         or settings_store.get(db, "sla.default_hours") or 0)
        run.payload_hash = _payload_hash(run.payload)
        ttl = (policy.ttl_hours if policy and policy.ttl_hours else settings.APPROVAL_TTL_HOURS)
        run.expires_at = run.requested_at + timedelta(hours=ttl)
        run.status = PENDING
        db.flush()
        _replace_stages(db, run, specs)

        # Risk-based auto-approve: a matching policy may pass a low-risk build
        # straight through, but only when EVERY declared condition holds. Always
        # recorded, so nothing is a silent bypass.
        reason = (auto_approve_reason(policy, {**(run.payload or {}), "branch": run.branch})
                  if policy else None)
        if reason:
            audit.record(db, "run.created", target=f"run:{run.id}",
                         summary=f"{run.pipeline} #{run.build_id} → {run.policy_name}",
                         detail={"environment": run.environment, "branch": run.branch})
            audit.record(db, "run.auto_approved", target=f"run:{run.id}",
                         summary=f"auto-approved: {reason}")
            _finish(db, run, approved=True, detail=f"auto-approved ({reason})")
        else:
            _activate_first(db, run)
            audit.record(db, "run.created", target=f"run:{run.id}",
                         summary=f"{run.pipeline} #{run.build_id} → {run.policy_name}",
                         detail={"environment": run.environment, "branch": run.branch})

    if not created:
        _maybe_reapprove_on_change(db, run, data)

    db.commit()
    db.refresh(run)
    if created and run.is_open():
        notify.dispatch(db, "created", run)
        active = run.active_stage()
        if active:
            notify.dispatch(db, "stage_open", run, active)
    return run


# ----------------------------------------------------------------- permissions
def is_requester(run, user) -> bool:
    """Did this user trigger the build? (separation of duties)"""
    names = {(run.triggered_by or "").strip().lower(),
             (run.triggered_by_email or "").strip().lower()} - {""}
    mine = {(user.username or "").strip().lower(),
            (user.display_name or "").strip().lower(),
            (user.email or "").strip().lower()} - {""}
    return bool(names & mine)


def can_act(db, run, user, position=None):
    """May `user` vote on `run` right now? Returns (allowed, reason, stage).

    `reason` is written for the approver, and is shown whether or not the answer
    is yes — the UI uses it as the explanation next to the buttons.
    """
    if run.status != PENDING:
        return False, f"This build is already {run.status}.", None

    stage = run.active_stage()
    if stage is None:
        return False, "No stage is currently open for voting.", None

    if not is_actionable(db, run, position):
        pos = queue_position(db, run) if position is None else position
        return False, (f"Queued behind {max(0, pos - 1)} other build(s) in "
                       f"{run.environment} (FIFO mode)."), stage

    # Clearing a stage takes TWO things, and there is no administrative override:
    # the permission to approve at all, and the specific role the stage names
    # (held directly or lent by an active delegation). Managing policies, users
    # or the queue does not make anyone an approver.
    if not can_approve_effective(db, user):
        return False, "Your roles do not allow approving builds.", stage

    if not holds_role_effective(db, user, stage.approver_role):
        return False, (f"“{stage.name}” is cleared by the "
                       f"{stage.approver_role} role, which you do not hold."), stage

    if run.requester_cannot_approve and is_requester(run, user):
        return False, "You triggered this build, so you cannot approve it.", stage

    if stage.has_voted(voter_key(user)):
        return False, "You have already voted on this stage.", stage

    # Approval time-window (business hours) applies to everyone who can approve;
    # to allow an out-of-hours release, turn the window off on the policy.
    if not window_open(run):
        from .window import describe
        return False, (f"Approvals for this build are limited to {describe(run)}; "
                       "it will be actionable inside that window."), stage

    # Change freeze (release blackout) — a live calendar entry, not a snapshot, so
    # declaring one pauses every matching build immediately.
    freeze = active_freeze(db, run.environment)
    if freeze is not None:
        until = f" until {freeze.ends_at:%Y-%m-%d %H:%M} UTC" if freeze.ends_at else ""
        return False, (f"A change freeze is in effect ({freeze.name or 'release freeze'})"
                       f"{until} — approvals are paused."), stage

    remaining = stage.approvals_needed()
    return True, (f"{remaining} more approval(s) needed for “{stage.name}”."
                  if remaining > 1 else
                  f"Your approval clears “{stage.name}”."), stage


# ---------------------------------------------------------------------- voting
def cast_vote(db, run, user, approve: bool, note: str = "") -> tuple[bool, str]:
    """Record one vote and advance the run. Returns (ok, message)."""
    allowed, reason, stage = can_act(db, run, user)
    if not allowed:
        return False, reason

    on_behalf = delegator_for_role(db, user, stage.approver_role)
    vote = Decision(
        run_id=run.id, run_stage_id=stage.id, voter_key=voter_key(user),
        username=user.username, display_name=user.label(),
        decision=APPROVED if approve else REJECTED, note=note or "",
        on_behalf_of=on_behalf, created_at=utcnow(),
    )
    db.add(vote)
    try:
        db.flush()
    except IntegrityError:
        # Two clicks racing: the (stage, voter) unique constraint settles it.
        db.rollback()
        return False, "You have already voted on this stage."

    db.refresh(stage)
    behalf = f" on behalf of {on_behalf}" if on_behalf else ""
    audit.record(db, "stage.approved" if approve else "stage.rejected",
                 target=f"run:{run.id}", **audit.for_actor(user),
                 summary=f"{'approved' if approve else 'rejected'} “{stage.name}”{behalf}",
                 detail={"stage": stage.name, "note": note or "", "on_behalf_of": on_behalf})

    if not approve:
        stage.status = REJECTED
        stage.completed_at = utcnow()
        for other in run.stages:
            if other.status == WAITING:
                other.status = SKIPPED
        ok, detail = _finish(db, run, approved=False, new_status=REJECTED)
        return True, f"Rejected at “{stage.name}”. {detail}"

    if stage.approvals_needed() > 0:
        db.commit()
        need = stage.approvals_needed()
        return True, (f"Approval recorded — “{stage.name}” still needs {need} more.")

    stage.status = APPROVED
    stage.completed_at = utcnow()

    nxt = next((s for s in run.stages if s.order_index > stage.order_index
                and s.status == WAITING), None)
    if nxt:
        nxt.status = ACTIVE
        nxt.activated_at = utcnow()
        db.commit()
        notify.dispatch(db, "stage_open", run, nxt)
        return True, (f"“{stage.name}” cleared. Now waiting on “{nxt.name}” "
                      f"({nxt.approver_role}).")

    ok, detail = _finish(db, run, approved=True, new_status=APPROVED)
    return True, f"All stages cleared — build approved. {detail}"


def cancel_run(db, run, user, note: str = "") -> tuple[bool, str]:
    """Admin override: abandon a run and fail its gate."""
    if run.status != PENDING:
        return False, f"This build is already {run.status}."
    for stage in run.stages:
        if stage.status in (WAITING, ACTIVE):
            stage.status = SKIPPED
            stage.completed_at = utcnow()
    db.add(Decision(
        run_id=run.id, run_stage_id=None, voter_key=voter_key(user),
        username=user.username, display_name=user.label(),
        decision=CANCELED, note=note or "", created_at=utcnow()))
    audit.record(db, "run.canceled", target=f"run:{run.id}", **audit.for_actor(user),
                 summary=f"canceled {run.pipeline} #{run.build_id}",
                 detail={"note": note or ""})
    ok, detail = _finish(db, run, approved=False, new_status=CANCELED)
    return True, f"Canceled. {detail}"


# ------------------------------------------------------------------ completion
def _claim(db, run, new_status: str) -> bool:
    """Atomically move a run out of `pending`. True if this caller won the race.

    Guards against two approvers clearing the final stage at the same instant and
    both reporting to Azure DevOps.
    """
    result = db.execute(
        update(ApprovalRun)
        .where(ApprovalRun.id == run.id, ApprovalRun.status == PENDING)
        .values(status=new_status, completed_at=utcnow())
    )
    return result.rowcount == 1


def _finish(db, run, approved: bool, new_status: str = None, detail: str = "") -> tuple[bool, str]:
    """End a run and report the outcome to Azure DevOps exactly once."""
    new_status = new_status or (APPROVED if approved else REJECTED)
    if not _claim(db, run, new_status):
        db.commit()
        return False, "This build was already completed by someone else."
    audit.record(db, f"run.{new_status}", target=f"run:{run.id}",
                 summary=f"{run.pipeline} #{run.build_id} → {new_status}")
    db.commit()
    db.refresh(run)
    notify.dispatch(db, "decided", run)
    ok, cb_detail = deliver_callback(db, run, approved)
    return ok, f"{detail + ' — ' if detail else ''}{cb_detail}"


def deliver_callback(db, run, approved: bool = None) -> tuple[bool, str]:
    """Send (or re-send) the TaskCompleted event for a finished run.

    Delivery is tracked separately from the decision on purpose: a human decision
    that we failed to transmit is still a decision, and must not be silently lost
    or replayed as 'undecided'. Failures land in `callback_state` and can be
    retried from the run page.
    """
    if run.is_open():
        return False, "Run is still open — nothing to report yet."
    if approved is None:
        approved = run.status == APPROVED

    mode = run.callback_mode or "build"
    if mode == "webhook":
        cfg = run.callback_config or {}
        if not cfg.get("url"):
            run.callback_state = CB_NONE
            run.callback_detail = "This policy uses a custom callback but no URL is set."
            db.commit()
            return True, run.callback_detail
        # Decrypt the config's secrets only in-memory, at the moment of sending.
        ok, detail = send_custom(decrypt_callback_config(cfg),
                                 _run_context(run, approved), approved)
    else:
        if not (run.callback or {}):
            run.callback_state = CB_NONE
            run.callback_detail = "No callback coordinates were supplied with this build."
            db.commit()
            return True, run.callback_detail
        cb = decrypt_callback(run.callback)   # bearer token decrypted only in-memory
        if mode == "azure_devops":
            cb["provider"] = "azure_devops"   # force ADO regardless of what the build sent
        ok, detail = send_decision(cb, approved)
    run.callback_attempts = (run.callback_attempts or 0) + 1
    run.callback_detail = detail
    if ok:
        run.callback_state = CB_MOCKED if settings.ADO_MOCK else CB_SENT
        run.callback_next_retry_at = None
    else:
        run.callback_state = CB_FAILED
        # Schedule the next automatic attempt with exponential backoff, until the
        # cap — after that a human retries from the run page.
        if run.callback_attempts < settings.CALLBACK_MAX_ATTEMPTS:
            delay = settings.CALLBACK_RETRY_BASE_SECONDS * (2 ** (run.callback_attempts - 1))
            run.callback_next_retry_at = utcnow() + timedelta(seconds=min(delay, 3600))
        else:
            run.callback_next_retry_at = None
    db.commit()
    return ok, detail


# ------------------------------------------------------------ scheduler tasks
def retry_due_callbacks(db) -> int:
    """Re-attempt failed callbacks whose backoff has elapsed. Returns how many."""
    due = db.execute(
        select(ApprovalRun).where(
            ApprovalRun.callback_state == CB_FAILED,
            ApprovalRun.callback_next_retry_at.is_not(None),
            ApprovalRun.callback_next_retry_at <= utcnow(),
        )
    ).scalars().all()
    for run in due:
        deliver_callback(db, run)
    return len(due)


def send_reminders(db) -> int:
    """Notify on pending runs approaching their TTL (once each)."""
    hours = settings.REMINDER_BEFORE_HOURS
    if hours <= 0:
        return 0
    soon = utcnow() + timedelta(hours=hours)
    due = db.execute(
        select(ApprovalRun).where(
            ApprovalRun.status == PENDING,
            ApprovalRun.reminder_sent.is_(False),
            ApprovalRun.expires_at.is_not(None),
            ApprovalRun.expires_at <= soon,
            ApprovalRun.expires_at > utcnow(),
        )
    ).scalars().all()
    for run in due:
        run.reminder_sent = True
        db.commit()
        notify.dispatch(db, "expiring", run, run.active_stage())
    return len(due)


def send_escalations(db) -> int:
    """When a run's active stage has sat unactioned past its escalate window,
    notify a fallback role's holders once.

    Different from a reminder: a reminder nudges the *same* approvers as the TTL
    approaches; an escalation reaches a DIFFERENT group because the first one is
    not responding.
    """
    candidates = db.execute(
        select(ApprovalRun).where(
            ApprovalRun.status == PENDING,
            ApprovalRun.escalated.is_(False),
            ApprovalRun.escalate_hours > 0,
        )
    ).scalars().all()
    now = utcnow()
    n = 0
    for run in candidates:
        stage = run.active_stage()
        started = (stage.activated_at if stage else None) or run.requested_at
        if not started or now - started < timedelta(hours=run.escalate_hours):
            continue
        run.escalated = True
        db.commit()
        target_role = run.escalate_role or (stage.approver_role if stage else "")
        audit.record(db, "run.escalated", target=f"run:{run.id}",
                     summary=(f"stage '{stage.name if stage else '?'}' unactioned for "
                              f"{run.escalate_hours}h → escalated to {target_role}"),
                     commit=True)
        notify.dispatch(db, "escalated", run, stage, extra={"role": target_role})
        n += 1
    return n


def check_sla_breaches(db) -> int:
    """Flag pending runs that have passed their SLA target and alert once each.

    The SLA is about *visibility* — how long a decision is taking against a promise
    — separate from the TTL (which fails the gate) and escalation (which widens the
    approver audience)."""
    candidates = db.execute(
        select(ApprovalRun).where(
            ApprovalRun.status == PENDING,
            ApprovalRun.sla_breached.is_(False),
            ApprovalRun.sla_hours > 0,
        )
    ).scalars().all()
    now = utcnow()
    n = 0
    for run in candidates:
        if not run.requested_at or now - run.requested_at < timedelta(hours=run.sla_hours):
            continue
        run.sla_breached = True
        audit.record(db, "run.sla_breached", target=f"run:{run.id}",
                     summary=(f"{run.pipeline} #{run.build_id} passed its "
                              f"{run.sla_hours}h SLA without a decision"), commit=True)
        notify.dispatch(db, "sla_breached", run, run.active_stage())
        n += 1
    return n


# ------------------------------------------------------------------- listing
def _filtered(query, status, environment):
    if status and status != "all":
        query = query.where(ApprovalRun.status == status)
    if environment:
        query = query.where(ApprovalRun.environment == environment)
    return query


# ---------------------------------------------------------------- visibility
def is_participant(db, run, user) -> bool:
    """Is this user actually on one of the run's stages?

    Deliberately ignores `run.view_all`: an auditor can see every run but is a
    participant in none, which is what scopes "retry the callback on runs I am an
    approver for" to the runs someone genuinely owns.
    """
    if user is None:
        return False
    return any(holds_role_effective(db, user, s.approver_role) for s in run.stages)


# Policy-scoped reads: you may see a run only if you are involved in it — a holder
# (or active delegate) of a role on one of its stages, or the person who triggered
# the build. Anyone with `run.view_all` sees everything. This gates the queue, run
# detail, counts and the notification feed alike, so nobody reads release contents
# outside their lane.
def can_view(db, run, user) -> bool:
    """May `user` see this run at all?"""
    if user is None or user.sees_all_runs:
        return True
    if is_requester(run, user):
        return True
    return any(holds_role_effective(db, user, s.approver_role) for s in run.stages)


def visible_run_ids(db, user):
    """Set of run ids `user` may see, or None meaning 'all' (admins/auditors).

    Computed by scanning stage→role references and requester identity. Console
    scale (thousands of runs); the id set feeds an IN(...) filter on the listing
    queries so pagination and counts stay correct under scoping."""
    if user is None or user.sees_all_runs:
        return None

    from .delegation import effective_role_keys
    ids = set()
    keys = effective_role_keys(db, user)
    if keys:
        for run_id, grp in db.execute(
                select(RunStage.run_id, RunStage.approver_role)).all():
            if group_keys(grp) & keys:
                ids.add(run_id)

    idents = {(user.username or "").strip().lower(),
              (user.display_name or "").strip().lower(),
              (user.email or "").strip().lower()} - {""}
    if idents:
        for rid, tb, tbe in db.execute(
                select(ApprovalRun.id, ApprovalRun.triggered_by,
                       ApprovalRun.triggered_by_email)).all():
            if (tb or "").strip().lower() in idents or (tbe or "").strip().lower() in idents:
                ids.add(rid)
    return ids


def _scope(query, visible):
    return query if visible is None else query.where(ApprovalRun.id.in_(visible))


# ------------------------------------------------------------------- listing
def list_runs(db, status="pending", environment="", limit=200, offset=0, user=None):
    visible = visible_run_ids(db, user)
    q = _scope(_filtered(select(ApprovalRun), status, environment), visible)
    q = q.order_by(ApprovalRun.requested_at.desc(), ApprovalRun.id.desc())
    return db.execute(q.limit(limit).offset(offset)).scalars().all()


def count_runs(db, status="pending", environment="", user=None) -> int:
    """Total matching the same filter as `list_runs` — the denominator for paging."""
    visible = visible_run_ids(db, user)
    q = _scope(_filtered(select(func.count(ApprovalRun.id)), status, environment), visible)
    return db.execute(q).scalar_one()


def latest_run_id(db) -> int:
    """Highest run id, used as the 'you have seen up to here' notification marker.
    Unscoped: ids are monotonic, so a global marker never hides a later visible run."""
    return db.execute(select(func.max(ApprovalRun.id))).scalar() or 0


def runs_since(db, since_id: int, limit: int = 20, user=None):
    """Pending builds that arrived after `since_id` and are visible, newest first."""
    visible = visible_run_ids(db, user)
    q = _scope(select(ApprovalRun).where(ApprovalRun.id > since_id,
                                         ApprovalRun.status == PENDING), visible)
    return db.execute(q.order_by(ApprovalRun.id.desc()).limit(limit)).scalars().all()


def counts_by_status(db, user=None) -> dict:
    visible = visible_run_ids(db, user)
    q = _scope(select(ApprovalRun.status, func.count(ApprovalRun.id)), visible)
    rows = db.execute(q.group_by(ApprovalRun.status)).all()
    return {status: n for status, n in rows}
