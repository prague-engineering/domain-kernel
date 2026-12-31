---
name: software-factory
description: >-
  Deliver a ready-for-agent Domain Kernel issue as a reviewed draft PR under
  Atlas, or perform one assigned factory role. Skip standalone issue drafting,
  design and PR review.
---

# Software factory

Grok Bot (Atlas) orchestrates delivery through T3 Code, which launches a fresh
Codex thread per assignment. Atlas manages deadlines and authorized GitHub
writes. Only the implementer changes code. Only Matej changes triage labels
or merges. Never release or deploy.

## Assign one role per thread

Atlas sets T3's Codex model to `gpt-6.3-astra` and `reasoningEffort` explicitly.
Use at least `xhigh` for planning and review, `medium` for implementation.
The [Codex role files](../../../.codex/agents/) configure native subagents only.

Pass the role, `$software-factory`, base and head SHAs, remaining limits and
relevant evidence. Give the planner the reviewed issue and later threads the
frozen contract. Omit chat history. Each thread reports to Atlas. Stop on
conflicts or limits. Never widen scope, delegate, write to GitHub or merge.
Planner and reviewer are read-only.

## Admit and plan

1. **Atlas** — Select an open issue [labeled ready-for-agent](../../../docs/agents/triage-labels.md).
   Skip issues with open PRs unless resuming that draft. Verify that blockers
   are closed and prerequisites integrated. For OwlStruct, require a published
   release with the needed capability.
2. Respect [AGENTS.md](../../../AGENTS.md) and issue restrictions. Confirm
   Matej's grant for implementation, commits, pushes and draft PR creation
   and updates. A standing grant can cover labeled issues. The label alone
   grants nothing. Apply the [tracker rules](../../../docs/agents/issue-tracker.md)
   and [issue standard](../github-issue-engineering-standards/SKILL.md) to
   splits and follow-ups.
3. **Planner** — Inspect the issue, affected code and tests. Draft the
   [contract](assets/contract.md) or check Atlas's draft. Cover all requirements
   in 3–7 observable criteria, each with a runnable command. Include mandatory
   guarantees and [checks for the affected areas](../domain-kernel-testing/SKILL.md).
4. For large changes (over roughly 400 lines, multiple subsystems or more than
   seven criteria), propose independently mergeable sub-issues. Map parent
   requirements to children, order dependencies and name the combined check.
   Each child needs its own admission and contract.
5. **Atlas** — Record Matej's approval of the contract or split, or approve
   within his explicit delegation. Freeze the approved text before coding.
   Escalate changed requirements. Never edit the frozen contract.

## Deliver the draft

1. **Implementer** — Make the smallest change that meets the contract. Send
   Atlas the first pushable change immediately. For behavior changes, show
   the failing test and rerun it after the fix. Report each criterion's
   command, observed result, status and evidence for the tested revision.
2. **Atlas** — Run the [pre-PR checks](../../../CONTRIBUTING.md#repository-wide-checks).
   Push that first change and open a **draft PR** with the issue, frozen
   contract and pending checks. Do not wait for CI or review. Push subsequent
   changes to the same PR.
3. **Reviewer** — Judge the full diff and evidence only against the contract.
   Limit rechecks to prior blockers and regressions introduced since review.
   Return the head SHA and [findings](../general-engineering-standards/references/agent-workflow.md#ge-101--precedence-and-execution-mode).
   For a **BLOCKER**, show how the diff violates a criterion, scope boundary
   or required guarantee. Classify other findings as **FOLLOW-UP**.
4. **Atlas** — Send only blockers for correction and commission a recheck of
   the new head. File follow-ups as issues when authorized. Otherwise give
   Matej issue drafts. Never fix follow-ups in this PR.
   Keep [security reports private](../../../SECURITY.md#reporting-a-vulnerability).
5. If the implementer cannot pass the checks or resolve an assigned blocker,
   give T3 the failure evidence for **one retry per issue** at `xhigh`.
   Launch a fresh implementer without the fixed `medium` profile. Escalate
   any further failure. A retry adds no review rounds.
6. Hand the reviewed draft to Matej when the current head has no blockers
   and all criteria, required checks, independent acceptance and CI pass.

## Stop and escalate

Keep the original implementation start time and counts across restarts.
Stop if there is no draft after **60 minutes**, **4 hours** elapse including
reviews and fixes, or the diff from the frozen base exceeds **150%** of
either budget. Allow **3 reviews total**, including the initial review.
If the third needs changes, stop before another fix or retry.

Atlas preserves the work and opens or keeps the draft with an escalation
note when authorized. Include the reason, head, unmet criteria,
time, rounds, retry use, diff against budget and decision needed. If posting
is unavailable or unauthorized, give Matej the note directly.
