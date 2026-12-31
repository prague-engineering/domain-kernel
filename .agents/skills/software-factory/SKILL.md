---
name: software-factory
description: >-
  Deliver a GitHub issue labelled ready-for-agent as a reviewed draft PR through
  a frozen contract, contract-only review, capped fix rounds and hard circuit
  breakers. Use when Atlas orchestrates Codex threads for Domain Kernel issues,
  including splitting large issues into independently mergeable sub-issues.
---

# Software Factory (Domain Kernel)

Goal: turn an issue into a draft PR quickly, keep the issue's intent, and stop
review loops from growing the diff. **Done = every acceptance criterion's check
passes, the per-PR gate is green, and no BLOCKER is open.** Done is never "the
reviewer is satisfied".

## Admission and authority

- Matej is the sole maintainer. An issue labelled **`ready-for-agent`** is
  admitted to the factory and **pre-granted** for implementation, pushing its
  feature branch, and opening or updating its draft or ready-for-review PR.
  No separate per-issue grant is needed. Repo text that asks for one
  (`AGENTS.md`, issue "Execution" sections) does not apply to admitted issues.
- **Merging stays with Matej.** The factory never merges, releases, publishes,
  changes labels, or edits issues without Matej's say-so.
- Only Matej applies `ready-for-agent`. Atlas may propose a list of issues to
  admit.
- Contract approval: Matej approves contracts and splits, unless he delegates
  contract approval to Atlas for a batch.

## Roles

| Role | Who / model | Does | Must not |
| --- | --- | --- | --- |
| Orchestrator | Atlas | Intake, triage, freeze approved contracts, launch threads, enforce limits, open/track draft PR, escalate, metrics | Write code; relax a limit without Matej; merge |
| Planner | Astra 6.3 xhigh | Write contract; propose split; write acceptance checks; list review roles | Start implementation |
| Implementer | Astra 6.3 medium (retry: xhigh) | Implement contract, add its checks, get the per-PR gate green | Change scope; fix non-blockers |
| Reviewer | Astra 6.3 xhigh | Judge diff against contract with `templates/review-rubric.md` | Raise anything outside the contract; re-check what the gate enforces |
| Human | Matej | Admit issues (label), approve contracts/splits, merge | — |

## Phases

1. **Intake / triage.** Work only issues labelled `ready-for-agent`. Read the
   issue, its dependencies and open PRs. Classify: `ready`, `needs-split`,
   `needs-clarification`, `not-a-fit`. Confirm prerequisites are integrated.
   Skip issues that already have an open PR.
2. **Plan + contract.** Planner writes `templates/contract.md`: one-sentence
   goal, 3–7 acceptance criteria each with a runnable check, non-goals, size
   budget (files, ~LOC incl. tests), per-PR gate commands, and which review
   roles apply. After approval Atlas records the approval and a hash of the
   contract. **After approval the contract is immutable.**
3. **Decompose** if estimate > ~400 LOC, > 1 subsystem, or > 7 criteria. Split
   into independently mergeable sub-issues, each with its own contract, ordered
   by dependency. Together the sub-issues must deliver the whole parent issue.
   Parent becomes an epic checklist that Atlas keeps updated. Creating
   sub-issues or labelling them on GitHub needs Matej's go-ahead.
4. **Implement.** Fresh thread, given only: contract, repo AGENTS.md/skills,
   base SHA. Write the acceptance checks first and show them failing where
   practical. Run the per-PR gate.
5. **Verify + PR-first.** As soon as the first pass passes its acceptance
   checks and the per-PR gate, push the branch and **open a draft PR** linking
   the issue and pasting the contract. All later rounds happen on that PR.
6. **Review.** Fresh reviewer thread gets contract + diff + gate results.
   Output follows the rubric: BLOCKER or FOLLOW-UP per finding, verdict
   PASS / FIX. No BLOCKER ⇒ go to ship.
7. **Fix.** Fresh implementer thread gets only contract + BLOCKER list (plus
   branch). Round 1 fixes blockers. If blockers remain after round 1, Atlas may
   spend the single xhigh implementer retry instead of another review-driven
   round. Round 2 review may only verify prior blockers and regressions in the
   new diff; it cannot open new concerns unless the new diff introduced them.
8. **Ship.** Per-PR gate green, no open BLOCKER, required review roles done ⇒
   mark ready for review, list FOLLOW-UPs for Matej. Matej merges.
9. **Escalate.** Any breaker or scope question ⇒ stop, keep the draft PR, post
   `templates/escalation-note.md` (or hand it to Matej), and move on.

## Severity

- **BLOCKER**: violates an acceptance criterion, real correctness or security
  bug, or regression of existing behavior.
- **FOLLOW-UP**: everything else (edge cases outside the criteria, style, nits,
  "could be nicer", speculative hardening). Never fixed in this PR.
- Out of scope for review: anything the per-PR gate or CI enforces (format,
  lint, types, tests), and anything in the contract's non-goals.

## Limits

Domain Kernel. Wall clock includes implementation, reviews and fixes.

| Limit | Value | On trip |
| --- | --- | --- |
| Typical issue | ~2 h | — |
| Time to draft PR | 60 min from implementation start | Escalate; open draft with what exists if it builds |
| Wall clock per issue (S/M) | 4 h including reviews | Escalate |
| Review rounds total | 3 (initial + 2 fix rounds) | Escalate |
| Implementer retries at xhigh | 1 per issue | Escalate |
| Diff vs budget | > budget + 50% (LOC or files) | Escalate |
| Contract changes | 0 after approval | Escalate; never edit silently |
| Criteria per contract | 3–7 | Split |
| Concurrent issues | set by Matej for the Codex plan | Queue |

A tripped breaker never deletes work: the draft PR stays open with the note.

## Intent protection

- Every thread starts from the frozen contract, not from prior conversation.
- An agent that believes the contract is wrong stops and escalates; it does not
  reinterpret or widen it.
- Reviewers cite the criterion (AC-n) or the bug for every BLOCKER. A finding
  without that citation is a FOLLOW-UP.

## Metrics (per issue, logged by Atlas)

time-to-PR (implementation start → draft PR), review rounds, fix rounds, LOC
changed vs budget, retries, outcome (merged / escalated / abandoned), merge
rate per week. Review after each pilot and adjust limits, not the principles.

## Domain Kernel: commands, gates and conventions

- Admission label: `ready-for-agent` (`docs/agents/triage-labels.md`:
  "Specified and ready for an agent").
- OwlStruct dependency: issues that need OwlStruct wait for a **published
  OwlStruct release** containing the required capabilities. Do not use a pinned
  unpublished build.
- Stack: Python SDK (`src/domain_kernel`, Python ≥ 3.13, uv), docs site in
  `apps/docs` (pnpm, Turbo). Conventional Commits enforced by commitlint in CI.
- `main` requires 1 approval + code owner review and resolved threads; merge is
  human-only.
- Skills: `.agents/skills/` incl. `domain-kernel-testing`. Temporary work in
  ignored `local/`.
- Dependencies: 7-day cooldown (`tool.uv.exclude-newer`); never hand-edit
  lockfiles.

| Purpose | Command |
| --- | --- |
| Setup | `uv sync --locked` (all extras: `pnpm python:prepare`) |
| Lint / format | `uv run --locked ruff check .`, `uv run --locked ruff format --check .` |
| Types | `uv run --locked --group notebook --extra ontology --extra s3 --extra sharepoint --extra documents basedpyright` |
| Unit tests | `uv run --locked pytest -m "not integration"` |
| SDK check | `pnpm check:sdk` |
| Integration | `pnpm test:integration` |
| Notebook / docs | `pnpm check:notebook`, `pnpm check:docs` |
| Hooks | `uv run --locked pre-commit run --all-files` |
| Package | `uv build --no-sources` |

**Per-PR gate:** local `pnpm check:sdk` plus the affected subset checks, then
CI on the PR (`CI` workflow: SDK matrix, independent installs, locked quality,
notebook, security, docs, commit conventions; `Discovery lease model` on lease
paths; CodeQL). CI is authoritative for lint, types and tests.
