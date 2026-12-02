"""Small shared helpers."""
from datetime import datetime, timezone


def utcnow() -> datetime:
    """Naive UTC 'now'.

    Every DateTime column in this service is naive-UTC, so all comparisons stay
    consistent. (datetime.utcnow() is deprecated in 3.12; this is the drop-in.)
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)


def normalize_group(raw: str) -> str:
    """Normalize one group name for comparison.

    Keycloak's group-membership mapper emits full paths ('/Demo/TeamLead').
    We compare case-insensitively on the path without its leading slash.
    """
    return (raw or "").strip().strip("/").lower()


def group_keys(raw: str) -> set[str]:
    """The set of names a single group should match on.

    '/Demo/Approvers-TeamLead' matches both the full path and the leaf, so a
    policy stage can be written as either 'Demo/Approvers-TeamLead' or just
    'Approvers-TeamLead'.
    """
    norm = normalize_group(raw)
    if not norm:
        return set()
    return {norm, norm.rsplit("/", 1)[-1]}


def normalize_groups(raws) -> list[str]:
    """Normalize a list of raw group names, de-duplicated, order preserved."""
    seen, out = set(), []
    for raw in raws or []:
        norm = normalize_group(raw)
        if norm and norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def csv_list(value: str) -> list[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


# Schemes safe to put in an href. Everything else — javascript:, data:, vbscript:,
# file: — is neutralized to "".
_SAFE_SCHEMES = ("http://", "https://", "mailto:")


def safe_url(value: str) -> str:
    """Neutralize a URL that arrived in an intake payload before it reaches a link.

    The build URL is attacker-influenced (whoever can call the intake endpoint
    sets it) and the console renders it as an href, so a `javascript:` URL there
    would be stored XSS. Applied at the API boundary, so no client can receive a
    dangerous URL in the first place.
    """
    url = (value or "").strip()
    if not url:
        return ""
    lowered = url.lower()
    if lowered.startswith("//"):          # protocol-relative — resolves off-site
        return ""
    if url.startswith("/"):               # same-origin relative path
        return url
    if any(lowered.startswith(scheme) for scheme in _SAFE_SCHEMES):
        return url
    return ""
