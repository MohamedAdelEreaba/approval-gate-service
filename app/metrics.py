"""Prometheus text metrics for /metrics — no external client library needed.

Gauges over the current database state: runs by status, pending stage backlog,
failed callbacks, active delegations, and a completion-latency summary. Cheap
aggregate queries; scrape from inside the network (the endpoint is unauthenticated).
"""
from sqlalchemy import func, select

from .models import (APPROVED, CB_FAILED, PENDING, ApprovalRun, Delegation,
                     RunStage)
from .util import utcnow


def _lines(name, help_text, mtype, samples):
    out = [f"# HELP {name} {help_text}", f"# TYPE {name} {mtype}"]
    for labels, value in samples:
        lbl = ("{" + ",".join(f'{k}="{v}"' for k, v in labels.items()) + "}") if labels else ""
        out.append(f"{name}{lbl} {value}")
    return out


def render_metrics(db) -> str:
    out = []

    by_status = dict(db.execute(
        select(ApprovalRun.status, func.count(ApprovalRun.id))
        .group_by(ApprovalRun.status)).all())
    out += _lines("approval_runs_total", "Runs by status", "gauge",
                  [({"status": s}, by_status.get(s, 0)) for s in
                   ("pending", "approved", "rejected", "expired", "canceled")])

    pending_stages = db.execute(
        select(func.count(RunStage.id)).where(RunStage.status == "active")).scalar_one()
    out += _lines("approval_active_stages", "Stages currently awaiting approval",
                  "gauge", [({}, pending_stages)])

    failed = db.execute(
        select(func.count(ApprovalRun.id)).where(
            ApprovalRun.callback_state == CB_FAILED)).scalar_one()
    out += _lines("approval_callbacks_failed", "Runs whose callback delivery failed",
                  "gauge", [({}, failed)])

    now = utcnow()
    active_delegations = sum(
        1 for d in db.execute(select(Delegation)).scalars().all() if d.active(now))
    out += _lines("approval_active_delegations", "Delegations in effect now",
                  "gauge", [({}, active_delegations)])

    # Completion latency (seconds) for approved runs — count/sum for a rate/avg.
    approved = db.execute(
        select(ApprovalRun.requested_at, ApprovalRun.completed_at)
        .where(ApprovalRun.status == APPROVED,
               ApprovalRun.completed_at.is_not(None))).all()
    durations = [(c - r).total_seconds() for r, c in approved if r and c]
    out += _lines("approval_completion_seconds_count",
                  "Number of approved runs with a completion time", "counter",
                  [({}, len(durations))])
    out += _lines("approval_completion_seconds_sum",
                  "Total seconds from request to approval", "counter",
                  [({}, round(sum(durations), 1))])

    return "\n".join(out) + "\n"
