"""Approval time-window (business-hours) evaluation.

A policy may restrict *when* its stages can be cleared — e.g. "weekdays 09:00–17:00
Europe/London". Outside the window the build simply waits; the window never fails a
gate. The window is snapshotted onto the run at intake, so editing the policy does
not change an in-flight build's rules.
"""
from datetime import datetime, time, timezone

try:
    from zoneinfo import ZoneInfo
except ImportError:                                # < 3.9, not expected here
    ZoneInfo = None


def _parse_hhmm(value, default):
    value = (value or "").strip()
    if not value:
        return default
    try:
        h, m = value.split(":")
        return time(int(h) % 24, int(m) % 60)
    except (ValueError, TypeError):
        return default


def _days(value):
    """Set of allowed weekday numbers (Mon=0). Empty spec = all days."""
    out = set()
    for part in (value or "").split(","):
        part = part.strip()
        if part.isdigit():
            out.add(int(part) % 7)
    return out


def _zone(name):
    if ZoneInfo:
        try:
            return ZoneInfo(name or "UTC")
        except Exception:
            return timezone.utc
    return timezone.utc


def is_open(win, now=None) -> bool:
    """Is the approval window open right now? `win` is any object with the
    window_* attributes (a policy or a run)."""
    if not getattr(win, "window_enabled", False):
        return True
    now = (now or datetime.now(timezone.utc)).astimezone(_zone(getattr(win, "window_tz", "UTC")))

    allowed_days = _days(getattr(win, "window_days", ""))
    if allowed_days and now.weekday() not in allowed_days:
        return False

    start = _parse_hhmm(getattr(win, "window_start", ""), time(0, 0))
    end = _parse_hhmm(getattr(win, "window_end", ""), time(23, 59, 59))
    return start <= now.time() <= end


_DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def describe(win) -> str:
    if not getattr(win, "window_enabled", False):
        return "always open"
    days = _days(getattr(win, "window_days", ""))
    day_str = ", ".join(_DAY_NAMES[d] for d in sorted(days)) if days else "every day"
    start = getattr(win, "window_start", "") or "00:00"
    end = getattr(win, "window_end", "") or "24:00"
    tz = getattr(win, "window_tz", "UTC") or "UTC"
    return f"{day_str} {start}–{end} {tz}"
