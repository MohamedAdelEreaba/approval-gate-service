"""In-process background scheduler.

One asyncio task that wakes every SCHEDULER_INTERVAL_SECONDS and does the periodic
housekeeping the request path shouldn't rely on:

  * retry failed Azure DevOps callbacks (exponential backoff) — so a transient
    outage self-heals instead of stranding a build;
  * expire overdue runs punctually, even when nobody is looking at the queue;
  * send "expiring soon" reminders once per run.

Runs in a single process. If you scale to multiple workers, only one should have
SCHEDULER_ENABLED=true (or run these from an external cron against the API).
"""
import asyncio
import logging

from .config import settings
from .db import SessionLocal
from .service import (check_sla_breaches, expire_stale, retry_due_callbacks,
                      send_escalations, send_reminders)

log = logging.getLogger("approval.scheduler")

_task: "asyncio.Task | None" = None


def _tick():
    """One housekeeping pass. Its own session; failures are logged, not fatal."""
    db = SessionLocal()
    try:
        expired = expire_stale(db)
        retried = retry_due_callbacks(db)
        reminded = send_reminders(db)
        escalated = send_escalations(db)
        breached = check_sla_breaches(db)
        if expired or retried or reminded or escalated or breached:
            log.info("scheduler: expired=%d retried_callbacks=%d reminders=%d "
                     "escalations=%d sla_breaches=%d",
                     expired, retried, reminded, escalated, breached)
    except Exception as exc:                        # never kill the loop
        log.warning("scheduler tick failed: %s", exc)
        try:
            db.rollback()
        except Exception:
            pass
    finally:
        db.close()


async def _loop():
    interval = max(5, settings.SCHEDULER_INTERVAL_SECONDS)
    log.info("scheduler started (every %ds)", interval)
    try:
        while True:
            await asyncio.sleep(interval)
            await asyncio.to_thread(_tick)          # DB work off the event loop
    except asyncio.CancelledError:
        log.info("scheduler stopped")
        raise


def start():
    global _task
    if not settings.SCHEDULER_ENABLED:
        log.info("scheduler disabled (SCHEDULER_ENABLED=false)")
        return
    if _task is None or _task.done():
        _task = asyncio.create_task(_loop())


async def stop():
    global _task
    if _task and not _task.done():
        _task.cancel()
        try:
            await _task
        except asyncio.CancelledError:
            pass
    _task = None
