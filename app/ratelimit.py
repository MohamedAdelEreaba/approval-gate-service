"""Login brute-force throttle.

In-process and keyed by (client IP, username): the service runs a single worker
by design (the FIFO/quorum logic assumes one process), so a shared in-memory
counter is exactly right and needs no external store. Scale-out would move this
to Redis, but nothing else about the design would change.
"""
import threading
import time

from .config import settings

_lock = threading.Lock()
# key -> (failure_count, first_failure_ts, locked_until_ts)
_state: dict[tuple[str, str], tuple[int, float, float]] = {}


def _key(ip: str, username: str) -> tuple[str, str]:
    return (ip or "?", (username or "").strip().lower())


def locked_seconds(ip: str, username: str, max_attempts: int | None = None) -> int:
    """Seconds remaining on a lockout for this pair, or 0 if not locked.

    `max_attempts`/`lockout_minutes` may be supplied by the caller from the runtime
    Settings store; they fall back to the environment defaults when omitted.
    """
    max_attempts = settings.LOGIN_MAX_ATTEMPTS if max_attempts is None else max_attempts
    if not max_attempts:
        return 0
    now = time.time()
    with _lock:
        entry = _state.get(_key(ip, username))
        if not entry:
            return 0
        _, _, locked_until = entry
        return int(locked_until - now) if locked_until > now else 0


def record_failure(ip: str, username: str, max_attempts: int | None = None,
                   lockout_minutes: int | None = None) -> None:
    max_attempts = settings.LOGIN_MAX_ATTEMPTS if max_attempts is None else max_attempts
    if not max_attempts:
        return
    now = time.time()
    minutes = settings.LOGIN_LOCKOUT_MINUTES if lockout_minutes is None else lockout_minutes
    window = max(1, minutes) * 60
    with _lock:
        key = _key(ip, username)
        count, first, _ = _state.get(key, (0, now, 0.0))
        # Start a fresh window if the last failure was long ago.
        if now - first > window:
            count, first = 0, now
        count += 1
        locked_until = now + window if count >= max_attempts else 0.0
        _state[key] = (count, first, locked_until)


def record_success(ip: str, username: str) -> None:
    with _lock:
        _state.pop(_key(ip, username), None)


def reset() -> None:
    """Tests only."""
    with _lock:
        _state.clear()
