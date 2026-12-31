---
name: software-factory
description: >-
  Deliver a Domain Kernel issue labeled ready-for-agent by Matej through Atlas,
  or perform one assigned factory role. Skip standalone issue drafting, design
  and PR review.
---

# Software factory

Grok Bot (Atlas) directs T3 Code to launch a fresh Codex thread per assignment.
Codex implementation threads commit locally. Atlas uses T3 Code to push the
issue branch and open or update the PR. Only Matej merges. Never release or deploy.

## Assign one role per thread

Atlas sets T3's Codex model to `gpt-6.3-astra` and `reasoningEffort` explicitly.
Use `medium` for `factory_implementer`, `xhigh` for `factory_retry` and at least
`xhigh` for planning and review. The [role files](../../../.codex/agents/)
configure native Codex subagents.

Pass the role, `$software-factory`, base and head SHAs, remaining limits and
relevant evidence. Give the planner the issue and later threads the frozen
contract. Omit chat history. Planner and reviewer are read-only. All threads
report to Atlas and stop on conflicts or limits. Never widen scope, delegate
or write to GitHub.

## Admit and plan

1. **Atlas** — Select an open issue that Matej, the sole maintainer, labeled
   [ready-for-agent](../../../docs/agents/triage-labels.md). Under his standing
   grant, that label authorizes implementation, local commits, issue branch
   pushes and opening or updating draft or ready PRs. This satisfies
   [AGENTS.md](../../../AGENTS.md) and replaces separate per-issue grants.
2. Skip issues with open PRs unless resuming that PR. Verify that blockers
   are closed and prerequisites integrated. For OwlStruct, require a published
   release with the needed capability.
3. **`factory_planner`** — Inspect the issue, code and tests. Draft the
   [contract](assets/contract.md) or check Atlas's draft. Cover all requirements
   in 3–7 observable criteria, each with a runnable command. Include mandatory
   guarantees and [checks for the affected areas](../domain-kernel-testing/SKILL.md).
4. For large changes (over roughly 400 lines, multiple subsystems or more than
   seven criteria), propose independently mergeable sub-issues. Map parent
   requirements to children, order dependencies and name the combined check.
   Each child needs its own admission and contract.
5. **Atlas** — Approve splits and contracts. Freeze the approved contract
   before coding. Escalate changed requirements to Matej without editing it.

## Deliver the PR

1. **`factory_implementer`** — Make the smallest change that meets the contract.
   Send Atlas the first local commit SHA immediately. For behavior changes,
   show the failing test and rerun it after the fix. Report each criterion's
   command, observed result, status and evidence for the tested revision.
2. **Atlas** — Run the [pre-PR checks](../../../CONTRIBUTING.md#repository-wide-checks).
   Open a **draft PR** on the first commit with the issue, frozen contract
   and pending checks. Do not wait for CI or review. Update the same PR.
3. **`factory_reviewer`** — Judge the full diff and evidence only against the
   contract. Limit rechecks to prior blockers and regressions introduced
   since review. Return the head SHA and [findings](../general-engineering-standards/references/agent-workflow.md#ge-101--precedence-and-execution-mode).
   For a **BLOCKER**, show how the diff violates a criterion, scope boundary
   or required guarantee. Classify other findings as **FOLLOW-UP**.
4. **Atlas** — Send only blockers for correction and have the reviewer
   recheck the new head. Under the standing grant, file follow-ups directly
   as issues with appropriate labels, never `ready-for-agent`. Never fix
   follow-ups in this PR. Apply the [tracker rules](../../../docs/agents/issue-tracker.md)
   and [issue standard](../github-issue-engineering-standards/SKILL.md) to
   follow-ups and splits. Keep [security reports private](../../../SECURITY.md#reporting-a-vulnerability).
5. If implementation or a blocker fix fails, assign **`factory_retry`** once
   per issue with the same frozen contract and failure evidence.
   Escalate any further failure. A retry adds no review rounds.
6. Mark the PR ready for review when the reviewed head has no blockers and
   all criteria, required checks, independent acceptance and CI pass.

## Stop and escalate

Keep the original implementation start time and counts across restarts.
Stop if there is no draft after **60 minutes**, **4 hours** elapse including
reviews and fixes, or the diff from the frozen base exceeds **150%** of
either budget. Allow **3 reviews total**, including the initial review.
If the third needs changes, stop before another fix or retry.

Atlas preserves the work and leaves a draft PR with an escalation note for
Matej. Include the reason, head, unmet criteria, time, rounds, retry use,
diff against budget and decision needed. If posting is impossible, give
Matej the note directly.
