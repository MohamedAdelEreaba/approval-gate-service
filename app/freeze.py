"""Change-freeze evaluation — release blackout windows.

A freeze is a one-off date range (a release freeze, a public holiday) during which
builds may not be approved. Unlike the business-hours window (a recurring weekly
schedule snapshotted onto each run), a freeze is a global calendar entry evaluated
live, so declaring one instantly pauses approvals for every matching build in flight.
"""
import fnmatch

from sqlalchemy import select

from .models import FreezeWindow
from .util import utcnow


def active_freeze(db, environment: str):
    """Return the freeze window currently blocking `environment`, or None.

    Matches by environment glob (``*`` = all). If several overlap, the one ending
    latest is returned, so the message names when approvals resume."""
    now = utcnow()
    rows = db.execute(
        select(FreezeWindow).where(FreezeWindow.enabled.is_(True))).scalars().all()
    hits = [
        f for f in rows
        if f.active(now)
        and fnmatch.fnmatch((environment or "").lower(),
                            (f.environment_pattern or "*").lower())
    ]
    if not hits:
        return None
    return max(hits, key=lambda f: (f.ends_at or now))
