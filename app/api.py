"""JSON API.

Two audiences, two auth schemes:
  * the pipeline calls POST /api/checks with a shared secret (X-Gate-Token);
  * humans/tools call everything else with a session cookie.

Nothing here is anonymous — an approval queue leaks PR descriptions, work items
and commit messages, so listing requires a signed-in user.
"""
import hmac
import json

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from . import ratelimit
from .config import settings
from .db import get_db
from .models import ApprovalRun, Comment
from .permissions import (RUN_CANCEL, RUN_RETRY_ANY, RUN_RETRY_OWN)
from .security import (authenticate_local, current_user, require, require_user,
                      start_session, voter_key)
from .util import safe_url
from .service import (IntakeRejected, can_act, can_view, cancel_run, cast_vote,
                      count_runs, deliver_callback, expire_stale, intake,
                      is_actionable, is_participant, latest_run_id, list_runs,
                      queue_position, queue_positions, runs_since)

router = APIRouter(prefix="/api", tags=["api"])


# ---- SPA authentication ---------------------------------------------------
def _user_dto(user):
    """Who you are and — the part the SPA actually drives off — what you may do.

    The client renders nav and action buttons from `permissions` alone, so a role
    added or edited at runtime changes the UI with no frontend release.
    """
    return {
        "username": user.username, "displayName": user.display_name,
        "email": user.email, "authSource": user.auth_source,
        "roles": user.role_list(), "groups": user.group_list(),
        "role": user.role,                      # display label only
        "permissions": sorted(user.permissions()),
    }


@router.get("/auth/config", summary="Which sign-in methods the SPA should offer")
def auth_config(db=Depends(get_db)):
    """Local-first: the SPA shows the username/password form, and the Keycloak
    button only when OIDC is configured."""
    from . import settings_store
    smtp_host = settings_store.get(db, "smtp.host")
    return {
        "localEnabled": settings.local_enabled,
        "keycloakEnabled": settings.keycloak_enabled,
        "authMode": settings.AUTH_MODE,
        "seedDemo": settings.SEED_DEMO,
        "keycloakLoginUrl": "/auth/login" if settings.keycloak_enabled else None,
        "environments": settings.ENVIRONMENTS,
        "queueMode": settings.QUEUE_MODE,
        # Self-service password reset needs both local accounts and a mail server
        # (host now comes from the Settings store, defaulting to the environment).
        "forgotPasswordEnabled": settings.local_enabled and bool(smtp_host),
    }


class LoginIn(BaseModel):
    username: str
    password: str


def _client_ip(request: Request) -> str:
    """The real client IP for rate-limiting.

    Behind the frontend proxy every connection's socket peer is nginx, so we take
    the client from a proxy header. `X-Real-IP` is set by the trusted proxy to the
    actual socket peer and is *overwritten* there, so a client can't spoof it — we
    prefer it over `X-Forwarded-For` (which is client-appendable). Falls back to the
    connection peer for direct/local access.
    """
    xri = (request.headers.get("x-real-ip") or "").strip()
    if xri:
        return xri
    return request.client.host if request.client else "?"


@router.post("/login", summary="Local username/password sign-in (JSON)")
def api_login(body: LoginIn, request: Request, db=Depends(get_db)):
    if not settings.local_enabled:
        raise HTTPException(status_code=400, detail="local login is disabled")

    # Brute-force throttle: refuse further attempts for a locked (IP, username)
    # pair before any password is checked, so a lockout can't be probed away.
    # Thresholds come from the runtime Settings store (default to the environment).
    from . import settings_store
    max_attempts = int(settings_store.get(db, "login.max_attempts") or 0)
    lockout_minutes = int(settings_store.get(db, "login.lockout_minutes") or 0)
    ip = _client_ip(request)
    wait = ratelimit.locked_seconds(ip, body.username, max_attempts)
    if wait:
        raise HTTPException(
            status_code=429,
            detail=f"Too many attempts. Try again in about {max(1, wait // 60)} minute(s).",
            headers={"Retry-After": str(wait)})

    user = authenticate_local(db, body.username, body.password)
    if not user:
        ratelimit.record_failure(ip, body.username, max_attempts, lockout_minutes)
        raise HTTPException(status_code=401, detail="Invalid username or password.")
    ratelimit.record_success(ip, body.username)
    start_session(request, user)
    return _user_dto(user)


@router.post("/logout", summary="Sign out (clear the session)")
def api_logout(request: Request):
    request.session.clear()
    return {"ok": True}


# ---- pipeline authentication ----------------------------------------------
def require_intake_token(x_gate_token: str = Header(default="", alias="X-Gate-Token")):
    """Shared secret for the check-intake endpoint.

    Empty INTAKE_TOKEN disables the check so the service still runs out of the
    box; set it for anything reachable beyond localhost.
    """
    expected = settings.INTAKE_TOKEN
    if not expected:
        return
    if not hmac.compare_digest(x_gate_token or "", expected):
        raise HTTPException(status_code=401, detail="invalid or missing X-Gate-Token")


# ---- intake ---------------------------------------------------------------
class CheckIn(BaseModel):
    """What the pipeline sends when a build reaches the gate.

    Note what is *absent*: the approval rules. The pipeline states facts about the
    build; the matching policy decides how many stages and approvals it needs.
    """
    externalKey: str = Field(..., min_length=1,
                             description="idempotency key, e.g. planId:jobId:taskInstanceId")
    pipeline: str = ""
    repo: str = ""
    buildId: str = ""
    runUrl: str = ""
    branch: str = ""
    environment: str = ""
    triggeredBy: str = ""
    triggeredByEmail: str = ""
    # Optional: pin a specific policy instead of matching on pipeline/env/branch.
    policyKey: str = ""
    payload: dict = Field(default_factory=dict,
                          description="release preview: services, workItems, pr, commits")
    callback: dict = Field(default_factory=dict,
                           description="planUrl, projectId, hubName, planId, jobId, "
                                       "taskInstanceId, authToken")


@router.post("/checks", summary="Register a build at the gate (called by the pipeline)",
             dependencies=[Depends(require_intake_token)])
def create_check(body: CheckIn, db=Depends(get_db)):
    # Guard the one unbounded field before it is stored, so a single oversized
    # build cannot fill the database.
    cap = settings.MAX_PAYLOAD_BYTES
    if cap and len(json.dumps(body.payload).encode()) > cap:
        raise HTTPException(status_code=413,
                            detail=f"payload exceeds {cap} bytes")
    try:
        run = intake(db, body.model_dump())
    except IntakeRejected as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {
        "id": run.id,
        "externalKey": run.external_key,
        "status": run.status,
        "policy": run.policy_name,
        "stages": [{"order": s.order_index, "name": s.name, "role": s.approver_role,
                    "minApprovals": s.min_approvals, "status": s.status}
                   for s in run.stages],
    }


# ---- serialization --------------------------------------------------------
def _stage_dto(stage):
    return {
        "order": stage.order_index, "name": stage.name,
        "role": stage.approver_role, "minApprovals": stage.min_approvals,
        "status": stage.status, "instructions": stage.instructions,
        "approvals": [{"by": d.display_name or d.username, "note": d.note,
                       "at": d.created_at.isoformat() if d.created_at else None}
                      for d in stage.decisions],
    }


def _run_dto(db, run, position=None, detail=False):
    cleared, total = run.progress()
    stage = run.active_stage()
    dto = {
        "id": run.id, "externalKey": run.external_key,
        "pipeline": run.pipeline, "repo": run.repo, "buildId": run.build_id,
        "runUrl": safe_url(run.run_url), "branch": run.branch, "environment": run.environment,
        "triggeredBy": run.triggered_by, "status": run.status,
        "policy": run.policy_name, "policyKey": run.policy_key,
        "stagesCleared": cleared, "stagesTotal": total,
        "currentStage": stage.name if stage else None,
        "currentStageRole": stage.approver_role if stage else None,
        "approvalsOutstanding": stage.approvals_needed() if stage else 0,
        "requestedAt": run.requested_at.isoformat() if run.requested_at else None,
        "expiresAt": run.expires_at.isoformat() if run.expires_at else None,
        "completedAt": run.completed_at.isoformat() if run.completed_at else None,
        "queuePosition": position if position is not None else queue_position(db, run),
        "actionable": is_actionable(db, run, position),
        "callbackState": run.callback_state, "callbackDetail": run.callback_detail,
    }
    if detail:
        dto["stages"] = [_stage_dto(s) for s in run.stages]
        dto["payload"] = run.payload or {}
    return dto


# ---- listing / detail -----------------------------------------------------
def _paginate(total: int, page: int, size: int):
    pages = max(1, -(-total // size))            # ceil
    page = min(max(1, page), pages)
    return page, pages


@router.get("/runs", summary="List builds at the gate (paginated)")
def api_list_runs(status: str = "pending", environment: str = "", page: int = 1,
                  pageSize: int = 0, db=Depends(get_db), user=Depends(require_user)):
    expire_stale(db)
    size = min(max(1, pageSize or settings.QUEUE_PAGE_SIZE), 200)
    total = count_runs(db, status, environment, user=user)
    page, pages = _paginate(total, page, size)
    runs = list_runs(db, status, environment, size, (page - 1) * size, user=user)

    # Positions are computed per environment once, not per run.
    cache, items = {}, []
    for run in runs:
        if run.environment not in cache:
            cache[run.environment] = queue_positions(db, run.environment)
        items.append(_run_dto(db, run, cache[run.environment].get(run.id, 0)))
    return {"items": items, "page": page, "pages": pages,
            "pageSize": size, "total": total}


# Literal paths must be registered BEFORE `/runs/{run_id}`, or "mine"/"bulk"
# would be parsed as a run id.
@router.get("/runs/mine", summary="My inbox: pending builds awaiting my decision")
def api_my_runs(db=Depends(get_db), user=Depends(require_user)):
    """Everything the queue would show as actionable *by me*, unpaginated — an
    approver's focused to-do list."""
    expire_stale(db)
    out = []
    for run in list_runs(db, "pending", "", 500, 0, user=user):
        allowed, reason, stage = can_act(db, run, user)
        if allowed:
            out.append(_run_dto(db, run))
    return {"items": out, "total": len(out)}


class BulkIn(BaseModel):
    ids: list[int]
    note: str = ""


@router.post("/runs/bulk/{action}", summary="Approve / reject / cancel several runs at once")
def api_bulk(action: str, body: BulkIn, db=Depends(get_db), user=Depends(require_user)):
    """Apply one action to many runs. Every run is checked individually with the
    same permission and eligibility rules as the single-run endpoints, so a bulk
    call can never do more than the equivalent clicks. Returns a per-run result."""
    if action not in ("approve", "reject", "cancel"):
        raise HTTPException(status_code=400, detail="action must be approve, reject or cancel")
    if action == "cancel" and not user.has(RUN_CANCEL):
        raise HTTPException(status_code=403, detail="requires permission: run.cancel")

    results, ok_count = [], 0
    for run_id in body.ids[:200]:
        run = db.get(ApprovalRun, run_id)
        if not run or not can_view(db, run, user):
            results.append({"id": run_id, "ok": False, "message": "not found"})
            continue
        if action == "cancel":
            ok, msg = cancel_run(db, run, user, body.note)
        else:
            ok, msg = cast_vote(db, run, user, action == "approve", body.note)
        ok_count += 1 if ok else 0
        results.append({"id": run_id, "ok": ok, "status": run.status, "message": msg})
    return {"action": action, "applied": ok_count, "total": len(results), "results": results}


@router.get("/runs/{run_id}/comments", summary="Discussion thread on a run")
def api_list_comments(run_id: int, db=Depends(get_db), user=Depends(require_user)):
    run = db.get(ApprovalRun, run_id)
    if not run or not can_view(db, run, user):
        raise HTTPException(status_code=404, detail="not found")
    rows = db.execute(
        select(Comment).where(Comment.run_id == run_id).order_by(Comment.created_at)
    ).scalars().all()
    return {"items": [{"id": c.id, "author": c.author, "body": c.body,
                       "at": c.created_at.isoformat() if c.created_at else None}
                      for c in rows]}


class CommentIn(BaseModel):
    body: str


@router.post("/runs/{run_id}/comments", status_code=201,
             summary="Add a comment to a run")
def api_add_comment(run_id: int, body: CommentIn, db=Depends(get_db),
                    user=Depends(require_user)):
    run = db.get(ApprovalRun, run_id)
    if not run or not can_view(db, run, user):
        raise HTTPException(status_code=404, detail="not found")
    text = (body.body or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="a comment cannot be empty")
    c = Comment(run_id=run_id, author_key=voter_key(user), author=user.label(),
                body=text[:4000])
    db.add(c)
    db.commit()
    db.refresh(c)
    return {"id": c.id, "author": c.author, "body": c.body,
            "at": c.created_at.isoformat() if c.created_at else None}


@router.get("/runs/{run_id}", summary="One build, with stages and release detail")
def api_get_run(run_id: int, db=Depends(get_db), user=Depends(require_user)):
    run = db.get(ApprovalRun, run_id)
    if not run or not can_view(db, run, user):
        raise HTTPException(status_code=404, detail="not found")
    return _run_dto(db, run, detail=True)


# ---- decisions ------------------------------------------------------------
class DecisionIn(BaseModel):
    note: str = ""


@router.post("/runs/{run_id}/cancel",
             summary="Abandon a run and fail its gate (run.cancel)")
def api_cancel(run_id: int, body: DecisionIn, db=Depends(get_db),
               user=Depends(require(RUN_CANCEL))):
    run = db.get(ApprovalRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="not found")
    ok, msg = cancel_run(db, run, user, body.note)
    if not ok:
        raise HTTPException(status_code=409, detail=msg)
    return {"ok": True, "status": run.status, "message": msg}


@router.post("/runs/{run_id}/callback/retry",
             summary="Re-send a failed Azure DevOps callback")
def api_retry_callback(run_id: int, db=Depends(get_db), user=Depends(require_user)):
    """Two ways to hold this: `run.callback.retry` for any run at all (the
    approver-admin keeping the queue unstuck), or `run.callback.retry.own` for
    runs you are actually an approver on."""
    run = db.get(ApprovalRun, run_id)
    if not run or not can_view(db, run, user):
        raise HTTPException(status_code=404, detail="not found")
    if not user.has(RUN_RETRY_ANY):
        if not (user.has(RUN_RETRY_OWN) and is_participant(db, run, user)):
            raise HTTPException(
                status_code=403,
                detail="requires permission: run.callback.retry "
                       "(or run.callback.retry.own on a run you approve)")
    ok, detail = deliver_callback(db, run)
    return {"ok": ok, "callbackState": run.callback_state, "detail": detail}


# Registered last: `{action}` is a catch-all on this path shape, so the specific
# routes above (cancel, callback/retry) must be matched first.
@router.post("/runs/{run_id}/{action}", summary="Approve or reject the current stage")
def api_decide(run_id: int, action: str, body: DecisionIn, db=Depends(get_db),
               user=Depends(require_user)):
    if action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="action must be approve or reject")
    run = db.get(ApprovalRun, run_id)
    if not run or not can_view(db, run, user):
        raise HTTPException(status_code=404, detail="not found")
    ok, msg = cast_vote(db, run, user, action == "approve", body.note)
    if not ok:
        raise HTTPException(status_code=409, detail=msg)
    return {"ok": True, "status": run.status, "message": msg,
            "run": _run_dto(db, run, detail=True)}


# ---- notifications --------------------------------------------------------
@router.get("/notifications", summary="Builds that arrived since you last looked")
def api_notifications(since: int = -1, db=Depends(get_db), user=Depends(require_user)):
    """Drives the UI's notification bar.

    `since` is the highest run id the client has already seen. Omitting it (or any
    negative value) *establishes* that marker and reports nothing new, so a fresh
    page never opens with a bar full of builds that are already on screen.

    Zero is a real marker, not "no marker" — someone watching an empty queue holds
    a marker of 0 and must still be told about the first build that arrives.
    """
    latest = latest_run_id(db)
    if since < 0:
        return {"latest": latest, "new": 0, "forYou": 0, "items": []}

    arrived = runs_since(db, since, user=user)
    items, for_you = [], 0
    for run in arrived:
        allowed, _, stage = can_act(db, run, user)
        for_you += 1 if allowed else 0
        items.append({
            "id": run.id, "pipeline": run.pipeline or run.repo, "buildId": run.build_id,
            "environment": run.environment, "branch": run.branch,
            "stage": stage.name if stage else None,
            "role": stage.approver_role if stage else None,
            "forYou": allowed,
        })
    return {"latest": max(latest, since), "new": len(items),
            "forYou": for_you, "items": items}


@router.get("/stream", summary="Server-sent events: new builds, near real-time")
async def api_stream(request: Request, since: int = -1, user=Depends(require_user)):
    """The push counterpart to /api/notifications: the client opens one
    EventSource and gets new builds as they arrive, instead of polling every 15s.

    Bounded and per-user; nginx is told not to buffer it (`X-Accel-Buffering`).
    Re-resolves the user each tick against a fresh session so nothing goes stale
    over a long-lived connection.
    """
    import asyncio
    import json as _json

    from .db import SessionLocal
    from .models import User

    uid = user.id

    async def gen():
        db = SessionLocal()
        try:
            marker = latest_run_id(db) if since < 0 else since
        finally:
            db.close()
        yield f"event: ready\ndata: {_json.dumps({'latest': marker})}\n\n"

        idle = 0
        while not await request.is_disconnected():
            db = SessionLocal()
            try:
                me = db.get(User, uid)
                if not me or not me.is_active:
                    break
                arrived = runs_since(db, marker, user=me)
                items = []
                for run in arrived:
                    allowed, _, stage = can_act(db, run, me)
                    items.append({
                        "id": run.id, "pipeline": run.pipeline or run.repo,
                        "buildId": run.build_id, "environment": run.environment,
                        "branch": run.branch, "stage": stage.name if stage else None,
                        "role": stage.approver_role if stage else None, "forYou": allowed,
                    })
                    marker = max(marker, run.id)
            finally:
                db.close()

            if items:
                yield f"data: {_json.dumps({'latest': marker, 'new': len(items), 'items': items})}\n\n"
                idle = 0
            else:
                idle += 1
                if idle % 6 == 0:                 # a comment line keeps the pipe warm
                    yield ": keep-alive\n\n"
            await asyncio.sleep(5)

    return StreamingResponse(
        gen(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no",
                 "Connection": "keep-alive"})


# ---- introspection --------------------------------------------------------
@router.get("/me", summary="Who am I, and what can I clear?")
def api_me(user=Depends(require_user)):
    return _user_dto(user)


@router.get("/runs/{run_id}/eligibility", summary="Can I act on this run, and why not?")
def api_eligibility(run_id: int, db=Depends(get_db), user=Depends(require_user)):
    run = db.get(ApprovalRun, run_id)
    if not run or not can_view(db, run, user):
        raise HTTPException(status_code=404, detail="not found")
    allowed, reason, stage = can_act(db, run, user)
    return {"allowed": allowed, "reason": reason,
            "stage": stage.name if stage else None}
