"""Delegation (out-of-office): temporarily lend approval authority to someone.

While a delegation is active, the delegate inherits the delegator's **roles** for
the purposes of *seeing* and *approving* runs — but still votes as themselves
(one vote per person), with the delegator recorded on the decision.

Note what is not inherited: permissions. A delegation lends you the delegator's
place in an approval stage, never their ability to manage policies or users.
"""
from sqlalchemy import select

from .models import Delegation, User
from .util import group_keys, utcnow


def active_delegations_to(db, user):
    """Delegations currently naming `user` as the delegate."""
    now = utcnow()
    rows = db.execute(
        select(Delegation).where(Delegation.delegate_id == user.id)).scalars().all()
    return [d for d in rows if d.active(now)]


def active_delegations_from(db, user):
    now = utcnow()
    rows = db.execute(
        select(Delegation).where(Delegation.delegator_id == user.id)).scalars().all()
    return [d for d in rows if d.active(now)]


def effective_role_keys(db, user):
    """The user's own role keys PLUS those of anyone who has delegated to them."""
    keys = set(user.role_keys())
    for d in active_delegations_to(db, user):
        delegator = d.delegator or db.get(User, d.delegator_id)
        if delegator:
            keys |= delegator.role_keys()
    return keys


def holds_role_effective(db, user, name):
    """Does the user hold role `name`, counting active delegations?"""
    wanted = group_keys(name)
    return bool(wanted) and bool(wanted & effective_role_keys(db, user))


def can_approve_effective(db, user):
    """May this person approve at all, counting an active delegation?

    A delegate who is not otherwise an approver still has to be able to act —
    that is the entire point of out-of-office cover. So `run.approve` is checked
    against the roles they can act with right now: their own plus the delegator's.

    Deliberately narrow: only this one permission is lent. A delegation never
    hands over policy or user administration, whatever the delegator holds.
    """
    from .permissions import RUN_APPROVE
    if user.has(RUN_APPROVE):
        return True
    for d in active_delegations_to(db, user):
        delegator = d.delegator or db.get(User, d.delegator_id)
        if delegator and delegator.has(RUN_APPROVE):
            return True
    return False


def delegator_for_role(db, user, name):
    """If the user can act on `name` ONLY via a delegation, return the delegator's
    label (for the on-behalf-of record); else "" (they hold it themselves)."""
    if user.holds_role(name):
        return ""
    wanted = group_keys(name)
    for d in active_delegations_to(db, user):
        delegator = d.delegator or db.get(User, d.delegator_id)
        if delegator and (wanted & delegator.role_keys()):
            return delegator.label()
    return ""
