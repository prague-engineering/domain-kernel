# Factory quick reference

**Domain** runs the outer loop of Domain Kernel's software factory.
A maintainer's
[`ready-for-agent` label](agents/triage-labels.md) authorizes work on that issue.

## Change explainer for every PR

Every PR, including ordinary contributions, must open with a
[change explainer](../CONTRIBUTING.md#change-explainer) of at most 600 words.
Reviewers block any PR with a missing or misleading explainer. Only the
[Pillow dependency bump](../CONTRIBUTING.md#temporary-explainer-exception)
may omit it and skip the explainer steps below.

## From issue to merge

The [same-parent path](factory-parent.md) is offline and on hold
pending explicit authorization. Only that path changes sequencing. Keep
individual admission, frozen contracts, evidence, limits and merge rules.

1. Domain checks prerequisites and assigns a fresh T3 Code thread per role.
   The read-only planner drafts a [contract](../.agents/skills/software-factory/assets/contract.md)
   with 3–7 observable criteria and a command for each. Map focused local
   checks, CI jobs and local commands for gaps before Domain freezes it.
2. For behavior changes, the implementer starts with a failing test.
   The implementer runs focused acceptance and regression checks, commits
   the smallest change that meets the contract and sends Domain
   the first commit SHA and a
   [change explainer](../.agents/skills/software-factory/assets/change-explainer.md).
   See the [filled example](factory-explainer-example.md).
3. Domain runs the [pre-PR checks](../CONTRIBUTING.md#repository-wide-checks)
   with `uv run --locked pre-commit run --all-files`, pushes and opens a draft.
   Put the explainer first, then a new `##` section for the frozen contract,
   status and checks. Keep the same PR and refresh the explainer after fixes.
4. For the PR gate, Domain verifies each criterion, required checks and CI
   on the PR head. Use successful CI on that exact SHA for the full SDK suite
   and other equivalent checks instead of repeating them locally. Record the
   SHA, job links, results and coverage in the PR. Run uncovered checks locally,
   including missing backends or configurations. Record commands and results.
   Local results cannot replace required CI.
   **Scoped results are provisional** until the full suite passes on `main`.
   Fail loudly on unmapped files or unknown impact. List checked, reused and
   skipped work with reasons. Never skip silently.
5. The independent, read-only reviewer judges the diff and evidence only
   against the frozen contract. Compare the explainer with the diff.
   Flag silent-failure risks even if all criteria pass.
   The implementer fixes only blockers. Domain reruns affected local checks,
   verifies CI and requests review on the new head. File follow-ups separately.
6. Before marking ready, Domain runs the [checker](../development/change_explainer.py)
   on the current description from a file or standard input. It checks the
   opening, headings, labels and 600-word limit. Require all criteria, checks,
   CI, independent acceptance and a clear review on the same head.

   ```sh
   uv run --locked python -m development.change_explainer < pr-body.md
   ```

7. With the PR gate passed and no independent review blockers, Domain may
   [merge](../CONTRIBUTING.md#review-and-merge) without asking, subject to the
   limits below. Only a maintainer can authorize release or publication.

## Stop and escalate to a maintainer

Stop for scope creep, any math or trust policy change, no draft within
**60 minutes**, **4 hours** total including fixes and review, or a diff over
**150%** of either file or line budget. Domain can assign one retry per issue.
The retry must update the explainer. Stop if the retry fails.
Allow **3 review rounds** total. If the third requires changes, escalate
before any fix, retry or fourth round.
Leave the draft open with the [escalation note](../.agents/skills/software-factory/SKILL.md#stop-and-escalate).

## Close threads

Domain immediately archives the planner thread at contract freeze, the
implementer or retry thread at handoff and each reviewer thread at the end
of its round. Use settle if archive is unavailable. After merge, close or
escalation, archive every settled thread for the issue. Only threads waiting
on something stay open.
