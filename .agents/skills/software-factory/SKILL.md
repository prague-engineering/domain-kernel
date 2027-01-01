---
name: software-factory
description: >-
  Deliver a Domain Kernel issue labeled ready-for-agent by a maintainer through Domain,
  or perform one assigned factory role. Skip standalone issue drafting, design
  and PR review.
---

# Software factory

Start with the [factory quick reference](../../../docs/factory.md).
**Domain** controls the outer loop of Domain Kernel's software factory.

Every PR must open with a [change explainer](../../../CONTRIBUTING.md#change-explainer).
A missing or misleading explainer is a **BLOCKER** on every PR. Only the
[Pillow dependency bump](../../../CONTRIBUTING.md#temporary-explainer-exception)
may omit it and skip its check. This exception also applies to handoffs and retries.

## Assign one role per thread

Domain launches a fresh Codex thread per assignment in T3 Code.
Select `gpt-6.3-astra` and set `reasoningEffort` explicitly.

- Use `high` for `factory_planner` and `factory_reviewer`, including every
  review round.
- Use `medium` for `factory_implementer`, `factory_retry` and all other roles,
  including blocker fixes.

The [role files](../../../.codex/agents/) configure native Codex subagents only.

Pass the role, `$software-factory`, base and head SHAs, remaining limits and
relevant evidence. Give the planner the issue and later threads the frozen
contract. Include the current PR description for review and open blockers
for fixes and rechecks. Omit chat history. Planner and reviewer are read-only.
Codex threads report to Domain and stop on conflicts or limits. Never widen
scope, delegate, push, edit GitHub or merge from a role thread.

Domain immediately archives each T3 Code thread when its role is settled.
Archive the planner when the contract freezes, the implementer or retry at
handoff, and each reviewer when the round ends. Use **settle** if archive
is unavailable. Only threads waiting on something stay open.

## Admit and plan

The [same-parent path](../../../docs/factory-parent.md) is offline and on hold
pending explicit authorization. Only that path changes sequencing. Keep
individual admission, frozen contracts, evidence, limits and merge rules.

For an authorized group, pass the ordered children, owners, prerequisite
evidence, current integration SHA and remaining review rounds to each role.
The planner maps child criteria to the parent check. Implementers hand off
distinct commits. Domain may start local child review before CI and allow
one eligible child ahead after focused checks. Use one branch and one draft
to main with coalesced checkpoints. Isolate fixes and revalidate affected
descendants. Reserve combined review within the three-round limit. Require
full final CI, all child criteria, independent combined review and parent
acceptance. Use the same Astra efforts and thread cleanup as above.

1. **Domain** — Select an open issue that a maintainer labeled
   [ready-for-agent](../../../docs/agents/triage-labels.md). The label grants
   standing authorization for implementation, local commits, pushes to the
   issue branch and opening or updating draft or ready PRs. This satisfies
   [AGENTS.md](../../../AGENTS.md) and replaces separate per-issue grants.
2. Skip issues with open PRs unless resuming that PR. Verify that blockers
   are closed and prerequisites integrated. For OwlStruct, require a published
   release with the needed capability.
3. **`factory_planner`** — Inspect the issue, code and tests. Draft the
   [contract](assets/contract.md) or check Domain's draft. Cover all requirements
   in 3–7 observable criteria, each with a runnable command. Include mandatory
   guarantees and [checks for the affected areas](../domain-kernel-testing/SKILL.md).
4. For large changes (over roughly 400 lines, multiple subsystems or more than
   seven criteria), propose independently mergeable sub-issues. Map parent
   requirements to children, order dependencies and name the combined check.
   Each child needs its own admission and contract.
5. **Domain** — Approve splits and contracts. Freeze the approved contract
   before coding. Escalate changed requirements to a maintainer without editing it.

## Plan verification once

The planner maps each required check to a focused local command or a CI job
and names the local command for any coverage gap. Keep focused acceptance
and regression checks local. Always run pre-commit and retain independent
acceptance and review.

For the full SDK suite and other checks that CI covers, use successful CI
on the exact candidate SHA instead of repeating the same work locally.
Domain records the SHA, job link, result and which checks it covers in the
PR. Compare scope, configuration, backends and matrix entries. Run uncovered
checks locally and record the commands and results. Leave planned CI checks
pending while they run. Never count skipped, failed or stale jobs as passes.
A local pass cannot replace required CI.

## Deliver the PR

1. **`factory_implementer`** — For behavior changes, write a failing test
   first, show the failure and rerun it after the smallest fix that satisfies
   the contract. Draft the [change explainer](assets/change-explainer.md).
   Send Domain the first local commit SHA and explainer immediately. Keep
   it current through fixes. Report each criterion's command, observed
   result, status and evidence for the tested revision.
2. **Domain** — Run the [pre-PR checks](../../../CONTRIBUTING.md#repository-wide-checks).
   Push the issue branch and open a **draft PR** on the first commit without
   waiting for CI or review. Put the explainer first (600 words maximum).
   Start a new `##` section for the issue, frozen contract, status and checks.
   Mark pending work explicitly. Keep the same PR and update the explainer
   and evidence for each head.
3. **Domain** — Run the PR gate before independent review. Verify the
   contract criteria, required checks and CI on the current head. Scoped
   checks must fail loudly on unmapped files or unknown impact. List what
   ran, what was reused and what was skipped with reasons. Never skip
   silently. Scoped results stay provisional until the full suite passes
   on `main`.
4. **`factory_reviewer`** — Independently judge the full diff and evidence
   only against the frozen contract. Compare the explainer with the diff.
   Apply the repository-wide explainer rule above. Flag silent-failure
   risks even when all criteria pass. For other blockers, show the violated
   criterion, scope boundary or required guarantee. Return the head SHA and
   [findings](../general-engineering-standards/references/agent-workflow.md#ge-101--precedence-and-execution-mode).
   Classify other findings as **FOLLOW-UP**.
5. **Domain** — Send only blockers for correction. Reapply the verification plan
   to the new head, rerun affected local checks and obtain independent
   review. Limit rechecks to prior blockers and regressions from fixes,
   including explainer drift. Under the
   standing grant, file follow-ups directly as issues with appropriate labels,
   never `ready-for-agent`. Never fix follow-ups in this PR. Apply the
   [tracker rules](../../../docs/agents/issue-tracker.md) and
   [issue standard](../github-issue-engineering-standards/SKILL.md) to
   follow-ups and splits. Keep [security reports private](../../../SECURITY.md#reporting-a-vulnerability).
6. If implementation or a blocker fix fails, assign **`factory_retry`** once
   per issue with the same frozen contract and failure evidence. Draft or
   refresh the explainer with the retry. Escalate any further failure.
   A retry adds no review rounds.

## Ready, merge and close

Before marking a PR ready, Domain runs
`uv run --locked python -m development.change_explainer` on the current
description via standard input. Require a passing result unless the PR is
exempt. Every factory PR still requires all criteria, required checks,
independent acceptance, CI and a clear independent review on the same head.

Under the maintainer's standing grant, Domain may merge a factory PR without asking
once the PR gate passes and the independent reviewer reports no blockers.
Follow the [merge requirements](../../../CONTRIBUTING.md#review-and-merge)
and the stop rules below. Only a maintainer can authorize release or publication.
Never release, publish or deploy as part of factory delivery.

After merge, close or escalation, Domain immediately archives every settled
factory thread for that issue, including the controller's when its work ends.
Use settle if archive is unavailable. Verify that only waiting threads remain open.

## Stop and escalate

Escalate scope creep, any change to math or trust policy, a budget overrun
or the need for a fourth review round to a maintainer. Keep the original
implementation start time and counts across restarts. Stop if there is no
draft after **60 minutes**, **4 hours** elapse including reviews and fixes,
or the diff from the frozen base exceeds **150%** of either the file or
line budget. Allow **3 reviews total**, including the initial review.
If the third needs changes, stop before another fix or retry.

Domain preserves the work and leaves a draft PR with an escalation note for
a maintainer. Include the reason, head, unmet criteria, time, rounds, retry use,
diff against budget and decision needed. If posting is impossible, give
a maintainer the note directly.
