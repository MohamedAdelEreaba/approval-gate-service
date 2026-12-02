# Policies, stages and groups

The approval flow lives here. A **policy** decides which builds it claims and what they
must clear; a **stage** is one step of that; a **group** says who may clear a stage.

- [The three concepts](#the-three-concepts)
- [How a group binds to a stage](#how-a-group-binds-to-a-stage)
- [How a policy is matched](#how-a-policy-is-matched)
- [When nothing matches](#when-nothing-matches)
- [Authoring a policy](#authoring-a-policy)
- [Stage rules](#stage-rules)
- [Editing policies safely](#editing-policies-safely)
- [Worked examples](#worked-examples)

---

## The three concepts

**Policy** — *"builds that look like this need these approvals."* A match (pipeline /
environment / branch globs) plus an ordered list of stages.

**Stage** — one step. Two things matter: **which group** clears it, and **how many** of
them must approve (`min_approvals`). Stage N+1 does not open until stage N has its quorum.

**Group** — lives in your identity provider (Keycloak). A stage names one.

```
Policy "demo-test"                       matches  */demoTest/test
  ├ Stage 1  Release lead      1 × release-leads
  ├ Stage 2  Security review   2 × security-review
  └ Stage 3  Release manager   1 × release-managers
```

A build matching that policy needs **four approvals from three different constituencies,
in order**, before its gate passes.

---

## How a group binds to a stage

There is **no link between your identity provider and this service other than a name**. No
registry, no dropdown, no foreign key. A stage's *Approver group* is a text field, compared
at decision time against the `groups` claim in the approver's token.

```
Keycloak                            this service
group "security-review"             Stage 2 "Security review"
  └ members: sec1, sec2               approver_group = "security-review"  ← same string
        │                             min_approvals  = 2
        └─ token: groups:["security-review"] ─┐
                                              ▼
                        sec1 may vote here  ; 2 such votes open stage 3
```

So "mapping a group to a stage" is literally *type the group's name into the stage*. The
binding is **late-bound by name**, which is why a group created in Keycloak is usable in a
policy immediately — no restart, no pipeline change, no sync step.

### Name matching rules

Comparison is lenient, so the same group works whether the provider sends a bare name or a
full path. Both the full path and the leaf segment match, case-insensitively, ignoring
surrounding slashes:

| Token claim | Stage's approver group | Matches |
|---|---|---|
| `security-review` | `security-review` | yes |
| `Security-Review` | `security-review` | yes — case-insensitive |
| `/security-review` | `security-review` | yes — leading slash ignored |
| `/Demo/security-review` | `security-review` | yes — leaf segment |
| `/Demo/security-review` | `Demo/security-review` | yes — full path |
| `security-review` | `security-reviews` | **no** |
| `security-review` | `security review` | **no** — a space is not a hyphen |
| *(no groups)* | `security-review` | **no** |
| `security-review` | *(empty)* | **no** — an empty group never matches |

This means Keycloak's *Full group path* mapper setting can be flipped either way without
breaking existing policies.

> ### Watch for a stage naming a group nobody's in
>
> A stage whose group matches no member is a stage **only an admin can clear** — builds
> queue behind it. Because groups are now a managed registry, the policy editor helps you
> avoid this: the *Approver group* field offers existing groups as a **dropdown**, and it
> **flags a stage that names a group no group matches** ("unknown group"). You *can* still
> type a not-yet-synced Keycloak group name on purpose; it simply won't be clearable until
> that group exists. If a stage seems stuck, the approver's `GET /api/me` groups and the
> stage's group (shown on the run page) are the things to compare — the refusal message
> names the expected group.

### Admins

Membership of `ADMIN_GROUP` (default `approval-admins`) makes someone an admin. Admins can
clear **any** stage regardless of its group, cancel runs, retry callbacks and author
policies. They are still subject to `requester_cannot_approve`.

---

## How a policy is matched

At intake the service picks exactly one policy for a build:

1. If the check call carried a **`policyKey`**, that policy is used (if it exists and is
   enabled). Matching is skipped entirely.
2. Otherwise every **enabled** policy is tested against the build's
   `(pipeline, environment, branch)` using glob patterns — `*` matches anything, `app-*`
   matches a prefix.
3. Among the matches: **highest `priority`** wins; ties go to the **most specific** (fewest
   `*` among the three patterns); remaining ties go to the **lowest id** (oldest).

Specificity as a tie-breaker means an exact rule beats a catch-all without anyone having to
hand-tune priority numbers:

```
policy A   * / demoTest / *        priority 5   specificity 1
policy B   app-a / demoTest / *    priority 5   specificity 2   ← wins
```

---

## When nothing matches

Controlled by `NO_POLICY_BEHAVIOR`:

| Value | Behaviour |
|---|---|
| `hold` *(default)* | The run gets a single stage requiring `ADMIN_GROUP`, named *"Unmatched build — admin review"*. Safe: an unrecognised build waits for a human rather than sailing through because a policy was deleted or mistyped. |
| `auto_approve` | The run is created with no stages and immediately reports `succeeded`. Use only if you are certain the pipeline calls the gate solely for builds that need one. |
| `reject` | Intake fails with **409**, so the pipeline fails loudly at the point of the mistake. |

---

## Authoring a policy

**Policies → + New policy** (admins only).

| Field | Meaning | Example |
|---|---|---|
| Key | stable identifier; also usable as `policyKey`. Fixed after creation. | `demo-test` |
| Name | shown on the queue cards and in run history | `Demo App — Test` |
| Description | free text for whoever edits it next | |
| Pipeline pattern | glob against the build's `pipeline` | `*` or `app-*` |
| Environment pattern | glob against `environment` | `demoTest` |
| Branch pattern | glob against `branch` | `test` |
| Priority | higher wins a tie | `10` |
| TTL hours | blank = `APPROVAL_TTL_HOURS` | blank |
| Enabled | disabled policies are ignored by matching | on |
| Requester cannot approve | the person who triggered the build may not approve it | on |

Then add stages in order. Use ↑ / ↓ to reorder and ✕ to remove; ordering is compacted to
1..N automatically.

| Stage field | Meaning |
|---|---|
| Name | shown on the queue card and the run timeline |
| Approver group | the group whose members may clear it — see [above](#how-a-group-binds-to-a-stage) |
| Min approvals | how many distinct members must approve (quorum) |
| Instructions | shown to approvers on the run page — say what to check |

---

## Stage rules

- Stages are cleared **strictly in order**. Only the `active` stage accepts votes.
- **One vote per person per stage.** Voting again is refused.
- A stage clears when it has `min_approvals` **approve** votes from distinct people who
  are in its group.
- **Any rejection ends the whole build immediately.** The remaining stages are marked
  `skipped` and the gate fails. There is no "reject this stage only".
- A person in the group of a *later* stage cannot vote early — they are told which stage is
  open and which group clears it.
- **Separation of duties:** if `requester_cannot_approve` is on, the person who triggered
  the build cannot approve it at any stage. Matching is on `triggeredBy` /
  `triggeredByEmail` against the approver's username, display name or email,
  case-insensitively.
- A policy with **no stages** passes builds straight through and reports `succeeded`
  immediately. The admin UI warns about this.

---

## Editing policies safely

**Editing a policy never changes builds already in the queue.** Stages are copied onto the
run at intake, so an in-flight approval cannot shift under the approvers, and deleting a
policy does not disturb the runs it already created (their `policy_name` is retained for
history).

Consequences worth knowing:

- Fixing a typo'd group **does not** unblock builds already stuck on it. Those runs keep
  the bad stage; clear them as an admin, or cancel and let the pipeline re-trigger.
- Adding a stage affects only builds admitted from that point on.
- Disabling a policy stops it claiming *new* builds; pending ones continue normally.

---

## Worked examples

**Three-stage production gate, two security reviewers**

```
key                  demo-test
match                * / demoTest / test        priority 10
stage 1  Release lead        1 × release-leads
stage 2  Security review     2 × security-review
stage 3  Release manager     1 × release-managers
```

**Light dev gate, any one of the dev approvers**

```
key                  demo-dev
match                * / demoDev / *            priority 10
stage 1  Dev gate            1 × demo-approvers-dev
```

**One pipeline needs an extra database sign-off**

Add a more specific policy at the same priority — specificity decides:

```
key                  demo-test-dbheavy
match                billing-api / demoTest / test    priority 10
stage 1  Release lead        1 × release-leads
stage 2  Security review     2 × security-review
stage 3  DBA sign-off        1 × dba-team
stage 4  Release manager     1 × release-managers
```

**A catch-all so nothing is ever unattended**

```
key                  catch-all
match                * / * / *                          priority 0
stage 1  Platform review     1 × approval-admins
```

With this present, `NO_POLICY_BEHAVIOR` never fires — every build matches something.
