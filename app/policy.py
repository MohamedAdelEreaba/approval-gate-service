"""Policy resolution: which stages does this build need, and in what order?

The pipeline never states its approval rules. It states *facts* about the build
(pipeline, environment, branch) and the service decides, from admin-authored
policies, how many stages there are, who clears each one, and how many approvals
each needs. Changing the approval flow is therefore an admin action in the UI,
not a pipeline commit.
"""
from fnmatch import fnmatchcase

from sqlalchemy import select

from .config import settings
from .models import ApprovalPolicy, PolicyStage

# What to do when a build arrives and no policy matches it.
HOLD, AUTO_APPROVE, REJECT = "hold", "auto_approve", "reject"


def _matches(policy: ApprovalPolicy, pipeline: str, environment: str, branch: str) -> bool:
    return (fnmatchcase(pipeline or "", policy.pipeline_pattern or "*")
            and fnmatchcase(environment or "", policy.environment_pattern or "*")
            and fnmatchcase(branch or "", policy.branch_pattern or "*"))


def _specificity(policy: ApprovalPolicy) -> int:
    """How many of the three match fields are pinned to something concrete.

    Used to break priority ties so `app-a / demoTest / test` wins over a
    `* / demoTest / *` catch-all without anyone having to hand-tune numbers.
    """
    return sum(1 for p in (policy.pipeline_pattern, policy.environment_pattern,
                           policy.branch_pattern) if (p or "*") != "*")


def match_policy(db, pipeline: str, environment: str, branch: str,
                 policy_key: str = "") -> ApprovalPolicy | None:
    """Resolve the policy for a build.

    An explicit `policyKey` on the check call wins (useful for a one-off gate);
    otherwise the best match on (pipeline, environment, branch) is used:
    highest priority, then most specific, then oldest.
    """
    if policy_key:
        return db.execute(
            select(ApprovalPolicy).where(ApprovalPolicy.key == policy_key,
                                         ApprovalPolicy.enabled.is_(True))
        ).scalar_one_or_none()

    enabled = db.execute(
        select(ApprovalPolicy).where(ApprovalPolicy.enabled.is_(True))
    ).scalars().all()
    candidates = [p for p in enabled if _matches(p, pipeline, environment, branch)]
    if not candidates:
        return None
    candidates.sort(key=lambda p: (-(p.priority or 0), -_specificity(p), p.id))
    return candidates[0]


def stage_specs(policy: ApprovalPolicy | None) -> list[dict]:
    """Flatten a policy into the stage snapshot stored on a run.

    Returned as plain dicts on purpose: the run must keep the stage definition as
    it was at intake, so later policy edits can't retroactively change what a
    build was approved under.
    """
    if not policy:
        return []
    return [{
        "order_index": i,
        "name": s.name or f"Stage {i}",
        "approver_role": s.approver_role or "",
        "min_approvals": max(1, s.min_approvals or 1),
        "instructions": s.instructions or "",
    } for i, s in enumerate(sorted(policy.stages, key=lambda s: s.order_index), start=1)]


def fallback_stage_specs() -> list[dict]:
    """The stage used when nothing matched and NO_POLICY_BEHAVIOR is `hold`.

    Deliberately restrictive: an unrecognised build waits for an admin rather than
    sailing through because a policy was deleted or mistyped.
    """
    return [{
        "order_index": 1,
        "name": "Unmatched build — admin review",
        "approver_role": settings.UNMATCHED_ROLE,
        "min_approvals": 1,
        "instructions": ("No approval policy matched this build. An administrator "
                         "must review it, or add a matching policy."),
    }]


def auto_approve_reason(policy, payload: dict) -> str:
    """If this policy would auto-approve a build with `payload`, say why; else "".

    Every declared condition must hold — the conditions only ever *narrow* what
    auto-approves, so an empty/misconfigured condition set with the flag on means
    "auto-approve everything this policy matches", which is intentional and loud
    (it still writes an audit line).
    """
    if not policy or not getattr(policy, "auto_approve_enabled", False):
        return ""
    cond = policy.auto_approve or {}
    payload = payload or {}

    services = payload.get("services") or []
    work_items = payload.get("workItems") or []

    max_services = cond.get("maxServices") or 0
    if max_services and len(services) > max_services:
        return ""
    if cond.get("requireNoWorkItems") and work_items:
        return ""
    branch_pattern = (cond.get("branchPattern") or "").strip()
    if branch_pattern and not fnmatchcase(payload.get("branch", "") or "", branch_pattern):
        return ""

    bits = []
    if max_services:
        bits.append(f"≤{max_services} service(s)")
    if cond.get("requireNoWorkItems"):
        bits.append("no work items")
    if branch_pattern:
        bits.append(f"branch {branch_pattern}")
    return "low-risk policy match" + (f" ({', '.join(bits)})" if bits else "")


def next_order_index(policy: ApprovalPolicy) -> int:
    return max((s.order_index or 0) for s in policy.stages) + 1 if policy.stages else 1


def renumber(policy: ApprovalPolicy) -> None:
    """Compact stage order to 1..N after an insert/delete/move."""
    for i, stage in enumerate(sorted(policy.stages, key=lambda s: s.order_index), start=1):
        stage.order_index = i


def move_stage(policy: ApprovalPolicy, stage: PolicyStage, delta: int, db=None) -> None:
    """Swap a stage with its neighbour (delta -1 = earlier, +1 = later).

    `order_index` is unique per policy and SQLite checks that per-statement, so a
    naive two-row swap collides mid-flush. When a session is supplied, the moving
    stage is parked at a sentinel index and the swap is flushed in steps.
    """
    ordered = sorted(policy.stages, key=lambda s: s.order_index)
    idx = ordered.index(stage)
    target = idx + delta
    if not (0 <= target < len(ordered)):
        return
    a, b = ordered[idx], ordered[target]
    if db is None:
        a.order_index, b.order_index = b.order_index, a.order_index
        return
    a_order, b_order = a.order_index, b.order_index
    a.order_index = -1                      # park out of the unique range
    db.flush()
    b.order_index = a_order
    db.flush()
    a.order_index = b_order
    db.flush()
