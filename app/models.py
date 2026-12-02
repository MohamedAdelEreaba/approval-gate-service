"""ORM models.

The shape of the domain:

    ApprovalPolicy   admin-authored rule: "builds matching (pipeline, environment,
      └ PolicyStage  branch) need these ordered stages, each needing N approvals
                     from a named group"

    ApprovalRun      one build waiting at the gate — created from ONE Azure DevOps
      └ RunStage     check call. Its stages are a SNAPSHOT of the policy's stages
          └ Decision taken at intake, so editing a policy never rewrites history.

A run holds the Azure DevOps callback coordinates and only reports back once
every stage has cleared (or immediately on the first rejection).
"""
from sqlalchemy import (Boolean, Column, DateTime, ForeignKey, Integer, String,
                        Text, UniqueConstraint)
from sqlalchemy.orm import relationship
from sqlalchemy.types import JSON

from .config import settings
from .db import Base
from .util import group_keys, utcnow

# ---- status vocabularies ---------------------------------------------------
# Run lifecycle.
PENDING, APPROVED, REJECTED, EXPIRED, CANCELED = (
    "pending", "approved", "rejected", "expired", "canceled")
OPEN_STATUSES = (PENDING,)
CLOSED_STATUSES = (APPROVED, REJECTED, EXPIRED, CANCELED)

# Stage lifecycle. A stage is `waiting` until the previous one clears, then
# `active` (collecting votes), then approved/rejected. `skipped` is used when the
# run ends before the stage was ever reached.
WAITING, ACTIVE, SKIPPED = "waiting", "active", "skipped"

# Callback delivery state on a run.
CB_NONE, CB_SENT, CB_FAILED, CB_MOCKED = "none", "sent", "failed", "mocked"

# Where an identity / an assignment came from.
SRC_LOCAL, SRC_KEYCLOAK, SRC_SYSTEM = "local", "keycloak", "system"


class Role(Base):
    """A named bundle of permissions — the ONLY thing that grants capability.

    A role does two jobs, and they are deliberately the same object:

      * it carries `permissions` (see app/permissions.py), which is what every
        guard in the service actually checks;
      * a policy stage names a role as its **approver pool** — whoever holds that
        role, directly or through a group, is who can clear that stage.

    So "each approver has their own role" is literally true: `security-review` is
    a role, its holders are the security approvers, and the stage names it.

    `is_system` marks the built-in roles: their permissions stay editable, but
    they cannot be deleted out from under the service.
    """
    __tablename__ = "roles"
    id = Column(Integer, primary_key=True)
    # Normalized identifier a stage binds to (lowercased path/leaf comparison).
    key = Column(String(191), unique=True, nullable=False, index=True)
    name = Column(String(191), default="")           # display name
    description = Column(Text, default="")
    source = Column(String(16), default=SRC_LOCAL)   # local | keycloak | system
    is_system = Column(Boolean, default=False)
    # List of permission strings. Stored as JSON so a role is one row, and the
    # catalogue can grow without a migration per permission.
    permissions = Column(JSON, default=list)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)
    updated_by = Column(String(191), default="")

    assignments = relationship("UserRole", back_populates="role",
                               cascade="all, delete-orphan")
    group_links = relationship("GroupRole", back_populates="role",
                               cascade="all, delete-orphan")

    def display(self):
        return self.name or self.key

    def perms(self) -> set:
        return set(self.permissions or [])

    def holder_count(self):
        """People holding this role directly. Group-inherited holders are counted
        by the API, which has the session to resolve them."""
        return len(self.assignments)


class UserRole(Base):
    """One user holding one role directly, tagged with how it got there.

    `source=keycloak` assignments are refreshed from the token on every login;
    `source=local` assignments are made by an administrator and persist.
    """
    __tablename__ = "user_roles"
    __table_args__ = (UniqueConstraint("user_id", "role_id", name="uq_user_role"),)
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role_id = Column(Integer, ForeignKey("roles.id", ondelete="CASCADE"), index=True)
    source = Column(String(16), default=SRC_LOCAL)   # local | keycloak
    added_by = Column(String(191), default="")
    added_at = Column(DateTime, default=utcnow)

    user = relationship("User", back_populates="role_assignments")
    role = relationship("Role", back_populates="assignments")


class Group(Base):
    """A collection of people — a team, a department, an on-call rota.

    A group grants **no capability of its own**. It is a convenience for handing
    the same set of roles to many people at once, and it is what a Keycloak group
    syncs into. Capability always comes from the roles attached to it.
    """
    __tablename__ = "groups"
    id = Column(Integer, primary_key=True)
    key = Column(String(191), unique=True, nullable=False, index=True)
    name = Column(String(191), default="")
    description = Column(Text, default="")
    source = Column(String(16), default=SRC_LOCAL)   # local | keycloak | system
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)
    updated_by = Column(String(191), default="")

    memberships = relationship("GroupMember", back_populates="group",
                               cascade="all, delete-orphan")
    role_links = relationship("GroupRole", back_populates="group",
                              cascade="all, delete-orphan")

    def display(self):
        return self.name or self.key

    def member_count(self):
        return len(self.memberships)

    def roles(self):
        return [link.role for link in self.role_links if link.role is not None]


class GroupMember(Base):
    """One user's membership of one group."""
    __tablename__ = "group_members"
    __table_args__ = (UniqueConstraint("user_id", "group_id", name="uq_group_member"),)
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    group_id = Column(Integer, ForeignKey("groups.id", ondelete="CASCADE"), index=True)
    source = Column(String(16), default=SRC_LOCAL)
    added_by = Column(String(191), default="")
    added_at = Column(DateTime, default=utcnow)

    user = relationship("User", back_populates="group_memberships")
    group = relationship("Group", back_populates="memberships")


class GroupRole(Base):
    """A role handed to every member of a group."""
    __tablename__ = "group_roles"
    __table_args__ = (UniqueConstraint("group_id", "role_id", name="uq_group_role"),)
    id = Column(Integer, primary_key=True)
    group_id = Column(Integer, ForeignKey("groups.id", ondelete="CASCADE"), index=True)
    role_id = Column(Integer, ForeignKey("roles.id", ondelete="CASCADE"), index=True)
    added_by = Column(String(191), default="")
    added_at = Column(DateTime, default=utcnow)

    group = relationship("Group", back_populates="role_links")
    role = relationship("Role", back_populates="group_links")


class User(Base):
    """A person who can sign in — local (password) or Keycloak (OIDC subject).

    Both kinds live in one table. `auth_source` records which; in hybrid mode both
    are active at once. Capability is NOT stored here — it is the union of the
    permissions on the roles the user holds, directly or through a group.
    """
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    subject = Column(String(255), unique=True, index=True)   # OIDC sub (keycloak)
    username = Column(String(128), unique=True, nullable=False, index=True)
    password_hash = Column(String(256), default="")          # local accounts
    display_name = Column(String(191), default="")
    email = Column(String(191), default="")
    auth_source = Column(String(16), default=SRC_LOCAL)      # local | keycloak
    is_active = Column(Boolean, default=True)
    last_login_at = Column(DateTime)
    # Bumping this invalidates all of THIS user's existing sessions immediately
    # ("sign out everywhere" / on deactivation). Sessions carry the epoch they
    # were minted at and are rejected when it no longer matches.
    session_epoch = Column(Integer, default=0)
    # Per-user notification preferences (channels + which events), overlaying the
    # system defaults. Shape: {"email": bool, "events": {stage_open: bool, ...}}.
    # Empty = use the defaults from the settings store.
    notify_prefs = Column(JSON, default=dict)

    role_assignments = relationship("UserRole", back_populates="user",
                                    cascade="all, delete-orphan")
    group_memberships = relationship("GroupMember", back_populates="user",
                                     cascade="all, delete-orphan")

    # ---- roles -------------------------------------------------------------
    def direct_roles(self):
        return [a.role for a in self.role_assignments if a.role is not None]

    def group_roles(self):
        """Roles inherited from the groups this user belongs to."""
        out = []
        for m in self.group_memberships:
            if m.group is not None:
                out.extend(m.group.roles())
        return out

    def roles(self):
        """Every role in effect — direct plus group-inherited, de-duplicated."""
        seen, out = set(), []
        for role in [*self.direct_roles(), *self.group_roles()]:
            if role.id not in seen:
                seen.add(role.id)
                out.append(role)
        return out

    def role_list(self):
        """Role keys in effect, for display."""
        return [r.key for r in self.roles()]

    def role_keys(self):
        """Every name the user's roles match on (path + leaf, lowercased).

        A policy stage naming `demo/security` or just `security` both resolve.
        """
        keys = set()
        for r in self.roles():
            keys |= group_keys(r.key)
        return keys

    def group_list(self):
        return [m.group.key for m in self.group_memberships if m.group is not None]

    # ---- capability --------------------------------------------------------
    def permissions(self) -> set:
        """The union of every permission on every role in effect."""
        perms = set()
        for role in self.roles():
            perms |= role.perms()
        return perms

    def has(self, *permissions) -> bool:
        """True if the user holds ANY of the given permissions."""
        mine = self.permissions()
        return any(p in mine for p in permissions)

    @property
    def sees_all_runs(self):
        """Whether policy-scoped visibility is lifted for this user."""
        from .permissions import RUN_VIEW_ALL
        return self.has(RUN_VIEW_ALL)

    @property
    def role(self):
        """Coarse label for display only — never used for a decision."""
        keys = self.role_list()
        return "+".join(keys) if keys else "no role"

    def label(self):
        return self.display_name or self.username

    def holds_role(self, name):
        """Does the user hold the role `name` (path or leaf)?

        This is the ONLY thing that decides who may clear a stage. There is no
        administrative override: managing policies or users does not make you an
        approver.
        """
        wanted = group_keys(name)
        return bool(wanted) and bool(wanted & self.role_keys())


# ---- policies (admin-authored) --------------------------------------------
class ApprovalPolicy(Base):
    """Which stages a build needs, and who clears them.

    Matching is glob-based on three fields; `priority` breaks ties (higher wins),
    so a specific rule can shadow a catch-all.
    """
    __tablename__ = "approval_policies"
    id = Column(Integer, primary_key=True)
    key = Column(String(64), unique=True, nullable=False, index=True)
    name = Column(String(191), default="")
    description = Column(Text, default="")

    # fnmatch patterns; "*" matches anything.
    pipeline_pattern = Column(String(191), default="*")
    environment_pattern = Column(String(191), default="*")
    branch_pattern = Column(String(191), default="*")

    priority = Column(Integer, default=0)
    enabled = Column(Boolean, default=True)
    # Separation of duties: the person who triggered the build can't approve it.
    requester_cannot_approve = Column(Boolean, default=True)
    # Overrides the global APPROVAL_TTL_HOURS when set.
    ttl_hours = Column(Integer)
    # Service-level agreement: target time (hours) from intake to a decision. When
    # exceeded, the run is flagged breached and an alert fires. 0 = no SLA. This is
    # about visibility/alerting, distinct from ttl (which expires the gate) and
    # escalation (which widens the approver audience).
    sla_hours = Column(Integer, default=0)

    # Approval window (business hours). When enabled, a stage may only be cleared
    # within these hours/days — outside it, the build waits. Empty = always open.
    window_enabled = Column(Boolean, default=False)
    window_days = Column(String(32), default="")     # CSV of 0-6 (Mon=0); empty = all
    window_start = Column(String(5), default="")     # "HH:MM" local; empty = 00:00
    window_end = Column(String(5), default="")       # "HH:MM" local; empty = 24:00
    window_tz = Column(String(64), default="UTC")

    # Escalation: if a stage sits active longer than this, notify a fallback role's
    # holders (once). 0 = no escalation. `escalate_role` empty falls back to the
    # stage's own approver role.
    escalate_hours = Column(Integer, default=0)
    escalate_role = Column(String(191), default="")

    # Risk-based auto-approve. When enabled, a build that matches this policy AND
    # satisfies every condition here bypasses the stages and passes immediately —
    # always recorded in the audit trail. Stored as one JSON blob so the set of
    # conditions can grow without a migration:
    #   { "maxServices": int,          # payload has at most this many services (0 = any)
    #     "branchPattern": "hotfix/*", # only these branches (empty = any)
    #     "requireNoWorkItems": bool } # payload carries no linked work items
    auto_approve_enabled = Column(Boolean, default=False)
    auto_approve = Column(JSON, default=dict)

    # How this policy reports the gate decision back:
    #   build        use whatever callback the build supplied (default, unchanged)
    #   azure_devops force the Azure DevOps TaskCompleted callback
    #   webhook      a custom HTTP call defined in `callback_config`
    callback_mode = Column(String(16), default="build")
    # For callback_mode=webhook. Shape (secrets encrypted at rest):
    #   { "url", "method", "headers":[{key,value}], "payload": "<$-template>",
    #     "authType": none|basic|bearer, "username", "password", "token" }
    # URL, header values and payload are $-templated with the run's fields at send
    # time ($externalKey, $status, $result, $approved, $buildId, $environment, …).
    callback_config = Column(JSON, default=dict)

    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)
    updated_by = Column(String(191), default="")

    stages = relationship(
        "PolicyStage", back_populates="policy", cascade="all, delete-orphan",
        order_by="PolicyStage.order_index")

    def summary(self):
        return " → ".join(f"{s.name} ({s.min_approvals}×{s.approver_role})"
                          for s in self.stages) or "no stages"


class PolicyStage(Base):
    """One ordered step of a policy: N approvals from the holders of one role."""
    __tablename__ = "policy_stages"
    __table_args__ = (UniqueConstraint("policy_id", "order_index", name="uq_policy_stage_order"),)
    id = Column(Integer, primary_key=True)
    policy_id = Column(Integer, ForeignKey("approval_policies.id", ondelete="CASCADE"), index=True)
    order_index = Column(Integer, default=1)
    name = Column(String(191), default="")
    # The role whose holders clear this stage (by key; see Role).
    approver_role = Column(String(191), default="")
    min_approvals = Column(Integer, default=1)
    instructions = Column(Text, default="")

    policy = relationship("ApprovalPolicy", back_populates="stages")


# ---- runs (one per build at the gate) --------------------------------------
class ApprovalRun(Base):
    __tablename__ = "approval_runs"
    id = Column(Integer, primary_key=True)

    # Idempotency: Azure DevOps retries check calls. Uniqueness here means a
    # retry refreshes the same run instead of duplicating the queue entry.
    external_key = Column(String(255), unique=True, index=True, nullable=False)

    # Build context (what the approver reviews).
    pipeline = Column(String(191), default="")
    repo = Column(String(191), default="")
    build_id = Column(String(64), default="")
    run_url = Column(Text, default="")
    branch = Column(String(191), default="")
    environment = Column(String(191), default="", index=True)
    triggered_by = Column(String(191), default="")
    triggered_by_email = Column(String(191), default="")

    # Which policy produced this run's stages (snapshotted by name/key so the
    # history stays readable even if the policy is later renamed or deleted).
    policy_id = Column(Integer, ForeignKey("approval_policies.id", ondelete="SET NULL"))
    policy_key = Column(String(64), default="")
    policy_name = Column(String(191), default="")
    # Snapshotted from the policy, for the same reason the stages are.
    requester_cannot_approve = Column(Boolean, default=True)
    # Approval-window snapshot (see ApprovalPolicy). Enforced at vote time.
    window_enabled = Column(Boolean, default=False)
    window_days = Column(String(32), default="")
    window_start = Column(String(5), default="")
    window_end = Column(String(5), default="")
    window_tz = Column(String(64), default="UTC")
    # Escalation snapshot (see ApprovalPolicy). Acted on by the scheduler.
    escalate_hours = Column(Integer, default=0)
    escalate_role = Column(String(191), default="")
    escalated = Column(Boolean, default=False)   # notified once, don't repeat

    status = Column(String(16), default=PENDING, index=True)

    # The rich "what will deploy" detail (services, work items, PR, commits, …).
    payload = Column(JSON, default=dict)
    # Azure DevOps callback coordinates — persisted so a restart can still answer.
    callback = Column(JSON, default=dict)
    # Per-policy callback snapshot (see ApprovalPolicy.callback_mode/config), taken
    # at intake so editing the policy never changes an in-flight build's reporting.
    callback_mode = Column(String(16), default="build")
    callback_config = Column(JSON, default=dict)

    requested_at = Column(DateTime, default=utcnow, index=True)
    expires_at = Column(DateTime)
    completed_at = Column(DateTime)

    # Result of reporting back to Azure DevOps.
    callback_state = Column(String(16), default=CB_NONE)
    callback_detail = Column(Text, default="")
    callback_attempts = Column(Integer, default=0)
    # When the scheduler should next attempt a failed callback (exponential backoff).
    callback_next_retry_at = Column(DateTime, index=True)
    # Whether an "expiring soon" reminder has already been sent for this run.
    reminder_sent = Column(Boolean, default=False)
    # SLA snapshot + breach flag (see ApprovalPolicy.sla_hours). Set once by the
    # scheduler when a still-pending run passes its target, so an alert fires once.
    sla_hours = Column(Integer, default=0)
    sla_breached = Column(Boolean, default=False)
    # Re-approval on change: a hash of the payload as last approved-against. A
    # re-intake with a different hash re-opens the run so nobody's approval carries
    # over to a build that changed under them. `reapproved_count` tracks how often.
    payload_hash = Column(String(64), default="")
    reapproved_count = Column(Integer, default=0)

    stages = relationship(
        "RunStage", back_populates="run", cascade="all, delete-orphan",
        order_by="RunStage.order_index")
    decisions = relationship(
        "Decision", back_populates="run", cascade="all, delete-orphan",
        order_by="Decision.created_at")

    # -- derived views used by the UI and API --
    def active_stage(self):
        for s in self.stages:
            if s.status == ACTIVE:
                return s
        return None

    def stages_cleared(self):
        return sum(1 for s in self.stages if s.status == APPROVED)

    def progress(self):
        """(cleared stages, total stages) — the '2 of 3' shown in the UI."""
        return self.stages_cleared(), len(self.stages)

    def is_open(self):
        return self.status in OPEN_STATUSES


class RunStage(Base):
    """A policy stage, copied onto a run at intake and then voted on."""
    __tablename__ = "run_stages"
    __table_args__ = (UniqueConstraint("run_id", "order_index", name="uq_run_stage_order"),)
    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("approval_runs.id", ondelete="CASCADE"), index=True)
    order_index = Column(Integer, default=1)

    # Snapshot of the policy stage (never a live reference).
    name = Column(String(191), default="")
    approver_role = Column(String(191), default="")
    min_approvals = Column(Integer, default=1)
    instructions = Column(Text, default="")

    status = Column(String(16), default=WAITING, index=True)
    activated_at = Column(DateTime)
    completed_at = Column(DateTime)

    run = relationship("ApprovalRun", back_populates="stages")
    decisions = relationship(
        "Decision", back_populates="stage", cascade="all, delete-orphan",
        order_by="Decision.created_at")

    def approvals(self):
        return [d for d in self.decisions if d.decision == APPROVED]

    def rejection(self):
        for d in self.decisions:
            if d.decision == REJECTED:
                return d
        return None

    def approvals_needed(self):
        return max(0, (self.min_approvals or 1) - len(self.approvals()))

    def has_voted(self, voter_key):
        return any(d.voter_key == voter_key for d in self.decisions)


class Decision(Base):
    """One person's vote on one stage. One vote per person per stage."""
    __tablename__ = "decisions"
    __table_args__ = (UniqueConstraint("run_stage_id", "voter_key", name="uq_stage_voter"),)
    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("approval_runs.id", ondelete="CASCADE"), index=True)
    run_stage_id = Column(Integer, ForeignKey("run_stages.id", ondelete="CASCADE"), index=True)

    # Stable identity of the voter: the OIDC subject when available, else the
    # username. Recorded alongside a human label for the audit trail.
    voter_key = Column(String(255), nullable=False)
    username = Column(String(191), default="")
    display_name = Column(String(191), default="")
    decision = Column(String(16), default=APPROVED)          # approved | rejected
    note = Column(Text, default="")
    # Non-empty when the vote was cast under a delegation (the person acted for).
    on_behalf_of = Column(String(191), default="")
    created_at = Column(DateTime, default=utcnow, index=True)

    run = relationship("ApprovalRun", back_populates="decisions")
    stage = relationship("RunStage", back_populates="decisions")


# ---- audit trail -----------------------------------------------------------
class AuditEvent(Base):
    """Append-only record of who did what — the compliance trail.

    Never updated or deleted by the app. Covers decisions, admin actions
    (policy/user/group changes), callbacks and lifecycle transitions.
    """
    __tablename__ = "audit_events"
    id = Column(Integer, primary_key=True)
    at = Column(DateTime, default=utcnow, index=True)
    action = Column(String(64), default="", index=True)   # e.g. "run.approved"
    actor = Column(String(191), default="")               # username, or "system"
    actor_key = Column(String(255), default="")           # stable voter/subject key
    target = Column(String(191), default="", index=True)  # e.g. "run:7", "policy:demo"
    summary = Column(Text, default="")
    detail = Column(JSON, default=dict)
    # Tamper-evidence: each event's hash covers its own fields plus the previous
    # event's hash, so the whole trail is a chain. Editing or deleting any row
    # breaks every hash after it, and /api/audit/verify proves it. (See audit.py.)
    prev_hash = Column(String(64), default="")
    entry_hash = Column(String(64), default="", index=True)


# ---- delegation (out-of-office) --------------------------------------------
class Delegation(Base):
    """One person hands their approval authority to another for a time window.

    While active, the delegate inherits the delegator's group memberships for the
    purpose of *approving* and *seeing* runs. The delegate still votes as
    themselves (one vote per person), with `on_behalf_of` recorded for the trail.
    """
    __tablename__ = "delegations"
    id = Column(Integer, primary_key=True)
    delegator_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    delegate_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    starts_at = Column(DateTime, default=utcnow)
    ends_at = Column(DateTime, index=True)
    note = Column(Text, default="")
    created_at = Column(DateTime, default=utcnow)

    delegator = relationship("User", foreign_keys=[delegator_id])
    delegate = relationship("User", foreign_keys=[delegate_id])

    def active(self, now=None):
        now = now or utcnow()
        return (self.starts_at or now) <= now and (self.ends_at is None or now < self.ends_at)


# ---- discussion ------------------------------------------------------------
class Comment(Base):
    """A note on a run — a place for approvers and the requester to discuss a
    build before (or after) a decision, separate from the terse decision note.

    Kept distinct from Decision: a comment changes nothing about the gate, so it
    is safe for anyone who can see the run to post one.
    """
    __tablename__ = "comments"
    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("approval_runs.id", ondelete="CASCADE"), index=True)
    author_key = Column(String(255), default="")     # stable identity (voter_key)
    author = Column(String(191), default="")          # human label
    body = Column(Text, default="")
    created_at = Column(DateTime, default=utcnow, index=True)

    run = relationship("ApprovalRun")


# ---- programmatic access ---------------------------------------------------
class ApiToken(Base):
    """A long-lived token for automation, acting AS the user who created it.

    The token inherits its owner's roles, so everything the RBAC already enforces
    applies unchanged — a token can never do more than the person who minted it.
    Only a SHA-256 of the secret is stored; the plaintext is shown once, at
    creation, and never again.
    """
    __tablename__ = "api_tokens"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name = Column(String(191), default="")
    prefix = Column(String(16), default="", index=True)   # first chars, for display + lookup
    token_hash = Column(String(64), default="", index=True)
    created_by = Column(String(191), default="")
    created_at = Column(DateTime, default=utcnow)
    last_used_at = Column(DateTime)
    expires_at = Column(DateTime)                          # nullable = never
    revoked = Column(Boolean, default=False)

    user = relationship("User")

    def usable(self, now=None):
        now = now or utcnow()
        if self.revoked:
            return False
        return self.expires_at is None or now < self.expires_at


# ---- localization ----------------------------------------------------------
class Locale(Base):
    """A language the console can be shown in — managed at runtime, not baked in.

    The frontend reads the enabled locales and their strings from the API, so an
    operator adds a language or edits any string from the admin UI without a
    rebuild. `dir` drives right-to-left mirroring for Arabic and the like.
    """
    __tablename__ = "locales"
    id = Column(Integer, primary_key=True)
    code = Column(String(16), unique=True, index=True)    # "en", "ar", "fr"
    name = Column(String(64), default="")                  # endonym: "English", "العربية"
    dir = Column(String(3), default="ltr")                 # ltr | rtl
    enabled = Column(Boolean, default=True)
    is_default = Column(Boolean, default=False)            # the fallback / first-visit language
    sort_order = Column(Integer, default=0)

    translations = relationship(
        "Translation", back_populates="locale", cascade="all, delete-orphan")


class Translation(Base):
    """One localized string: (locale, key) → value. The whole message catalogue
    lives here, so translations are content an admin edits, not code."""
    __tablename__ = "translations"
    __table_args__ = (UniqueConstraint("locale_id", "key", name="uq_locale_key"),)
    id = Column(Integer, primary_key=True)
    locale_id = Column(Integer, ForeignKey("locales.id", ondelete="CASCADE"), index=True)
    key = Column(String(128), index=True)                  # e.g. "nav.queue"
    value = Column(Text, default="")
    updated_by = Column(String(191), default="")
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    locale = relationship("Locale", back_populates="translations")


# ---- runtime settings ------------------------------------------------------
class Setting(Base):
    """A single runtime-configurable setting, overlaying its coded default.

    The registry in app/settings_store.py defines what's known; this table only
    holds values an admin has changed from default, so the Settings UI is governed
    and audited without a redeploy. Security-critical config (SECRET_KEY, DB URL)
    stays in the environment and is never stored here.
    """
    __tablename__ = "settings"
    id = Column(Integer, primary_key=True)
    key = Column(String(128), unique=True, index=True)
    value = Column(JSON, default=dict)                      # {"v": <any>}
    updated_by = Column(String(191), default="")
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)


# ---- self-service password reset -------------------------------------------
class PasswordReset(Base):
    """A one-time, time-limited token for 'forgot password' on a local account.

    Only a hash of the token is stored; the plaintext is emailed once. Consumed on
    use so a link can't be replayed."""
    __tablename__ = "password_resets"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash = Column(String(64), index=True)
    created_at = Column(DateTime, default=utcnow)
    expires_at = Column(DateTime)
    used = Column(Boolean, default=False)

    user = relationship("User")


# ---- change-freeze calendars -----------------------------------------------
class FreezeWindow(Base):
    """A blackout period during which builds may not be approved — a release
    freeze or a holiday. Scoped to environments by a glob; while active and
    matching, approvals are held (like the business-hours window, but a one-off
    date range). Users with the override permission are exempt."""
    __tablename__ = "freeze_windows"
    id = Column(Integer, primary_key=True)
    name = Column(String(191), default="")
    starts_at = Column(DateTime, index=True)
    ends_at = Column(DateTime, index=True)
    environment_pattern = Column(String(191), default="*")   # glob; * = all
    reason = Column(Text, default="")
    enabled = Column(Boolean, default=True)
    created_by = Column(String(191), default="")
    created_at = Column(DateTime, default=utcnow)

    def active(self, now=None):
        now = now or utcnow()
        return (self.enabled and (self.starts_at is None or self.starts_at <= now)
                and (self.ends_at is None or now < self.ends_at))


# ---- policy-change approval (four-eyes) ------------------------------------
class PolicyChangeRequest(Base):
    """A proposed create/update/delete of a policy, awaiting a second admin's
    approval before it is applied. Enables four-eyes governance over the rules
    themselves (policy-as-code change control)."""
    __tablename__ = "policy_change_requests"
    id = Column(Integer, primary_key=True)
    policy_id = Column(Integer, ForeignKey("approval_policies.id", ondelete="SET NULL"))
    policy_key = Column(String(64), default="")
    action = Column(String(16), default="update")            # create | update | delete
    proposed = Column(JSON, default=dict)                    # full desired policy DTO
    before = Column(JSON, default=dict)                      # snapshot for the diff
    summary = Column(Text, default="")
    status = Column(String(16), default="pending", index=True)  # pending|approved|rejected|applied
    author = Column(String(191), default="")
    author_key = Column(String(255), default="")
    reviewer = Column(String(191), default="")
    review_note = Column(Text, default="")
    created_at = Column(DateTime, default=utcnow, index=True)
    reviewed_at = Column(DateTime)


