# Same-parent delivery

**Production is on hold.** This is an offline decision aid. It reads one
snapshot and prints advice. It cannot authorize work, acquire a lock, inspect
Git, contact GitHub or change state. A later explicit authorization is required
before using this path on live work, including creating the branch or draft.

## What changes for a group

Only the sequencing below overrides the [ordinary factory](factory.md).
Keep unrelated work on the ordinary path. Domain owns admission, the integration
branch, all remote actions and the final decision. Use one short-lived branch
from `main` and one draft PR back to `main` for the whole group.

1. Select tightly related children of one parent with a shared observable
   outcome. Record the parent's requirement map and combined acceptance command.
   Check each open child's maintainer-applied `ready-for-agent`, authorization,
   PR conflicts, scope, owner and frozen contract separately. A parent grants
   nothing to its children and cannot be a child of itself. Keep every hard
   block, external prerequisite and OwlStruct publication requirement. Only a
   declared earlier sibling may
   satisfy an integration prerequisite locally, after its distinct commit is
   on the current chain and its focused checks pass. Never waive a hard block.
2. Keep one integration writer. Domain serializes decisions, rereads the
   current state and records the active assignment before dispatch. A dry run
   can be replayed and provides no concurrency protection. Each implementer
   starts with a failing test, runs focused acceptance and regression checks,
   and hands off a distinct child commit and explainer. Retain the base, SHA,
   frozen criteria, commands, results, review and independent acceptance per
   child. Start independent child review locally before PR CI when useful.
   During review or CI, allow at most one eligible child ahead. Wait before
   starting another until the earlier review and checkpoint clear.
3. After authorization and pre-PR checks, open the draft at the first focused
   handoff. Review and acceptance may proceed in either order. Each must
   be pending, running or passing on that commit. Reject stale, failed or
   cancelled results. Open the draft before dispatching the second child.
   Keep the explainer first and update the same draft. Coalesce intermediate
   commits. Checkpoint again at the final candidate or a verified correction.
   Let a running check finish. Do not push merely to report progress
   or repeat a successful checkpoint. Diagnose
   cancellations before authorizing a rerun on the original checkpoint.
   For failure, require a corrected head. A checkpoint decision only
   recommends submission. Await fresh CI.
4. On failure, cancellation, conflict or changed prerequisites, pause affected
   and downstream work immediately. Preserve the old verdicts. Assign only
   verified blockers. Parallel fixes require independent dependencies, separate
   owners, disjoint files and isolated worktrees from pinned revisions. Verify
   real paths, aliases and worktree isolation before recording them. Serialize
   uncertain or conflicting fixes. Domain alone integrates one at a time,
   recording each fix separately. Rebuild the affected suffix, invalidate
   stale checks, reviews and acceptances, rerun affected and downstream checks
   and request fresh review. Keep earlier unaffected evidence with its SHA.
5. On the final head require full green CI, pre-commit, local coverage gaps,
   the current explainer check, independent revalidation of every child's
   criteria, parent acceptance and a fresh independent combined review of
   the whole diff and evidence. Use fresh read-only reviewers independent
   of all authors and fixers in the group. Apply the same independence
   rule to child reviewers and acceptors. Reserve at least one of each
   child's three rounds for combined review. Charge each combined round
   to every child. A diagnosed CI cancellation rerun on the same accepted
   head after a passing combined review consumes no additional review round. Retain
   retry, clock, budget, escalation, [merge](../CONTRIBUTING.md#review-and-merge)
   and post-merge `main` requirements. Never reset counts after fixes.

## Run a synthetic example

From the repository root with the development environment installed, try this
two-child snapshot. The first command advises starting `a`. The second holds.

```sh
python -m development.factory_parent <<'JSON'
{
  "action":"start", "resume":true, "active":null, "limits_clear":true,
  "parent":"P", "base":"0000000000000000000000000000000000000000",
  "elapsed":12, "work":[[1,6],[4,8]], "waiting":[[3,7],[5,10]],
  "children":[
    {"id":"a","parent":"P","owner":"alice","contract":"a-v1","requires":[],
     "related":true,"ready":true,"authorized":true,"frozen":true,
     "external_clear":true,"blocked":false},
    {"id":"b","parent":"P","owner":"bob","contract":"b-v1","requires":["a"],
     "related":true,"ready":true,"authorized":true,"frozen":true,
     "external_clear":true,"blocked":false}
  ]
}
JSON
echo '{}' | python -m development.factory_parent
```

Exit 1 means hold. Exit 0 recommends only the requested step. Missing action
defaults to hold. Unknown fields, duplicate keys and invalid types fail closed.
See the [synthetic fixtures](../tests/unit/tooling/test_factory_parent.py)
for complete, recovery and fix requests and the [schema](../development/factory_parent.py)
for field types.

## Snapshot evidence

Domain verifies source records and supplies attestations. Never infer a pass
from an absent job or copy a SHA forward. Keep an evidence ledger keyed by
parent, child, immutable contract ID, base and full lowercase commit SHA.
Record reviewer and acceptor identities, job links, observed results and
coverage there. Domain verifies Git ancestry and the identities of all fixers
against that ledger. The gate checks consistency within one snapshot.

- Set `resume` only for an explicitly resumed simulation. Supply `active` as
  the active writer ID or explicit null. Set `limits_clear` only after checking
  ordinary stop rules, retry and review counts, impact mapping and ownership.
  `requires` lists earlier siblings only. `external_clear` covers all other
  dependencies. Order children by integration and leave unstarted deliveries absent.
- For each integrated child add `delivery` with `base`, `commit`, `reviewer`,
  `acceptor`, `rounds`, `focused`, `review` and `acceptance`. Each result
  is the exact passing commit or `pending`, `running`, `failed` or `cancelled`.
  Use zero rounds only while review is pending. Each base must match the preceding
  commit or parent base. `start` selects the first undelivered child.
  A failed result can be proposed for `fix`
  with `fixes` entries containing `child`, unique `workspace` ID and canonical
  repository-relative file `paths`. Every direct and transitive prerequisite
  must have passing focused checks on its current commit and be accepted or
  under active review, even when omitted from `fixes`. Independent fixes
  can proceed. Clear assignments after handoff.
- For a failed CI run, list the affected child IDs in `ci.blockers`. Only
  children included in that checkpoint qualify. Until Domain resolves a
  cancellation or attributes a failure, pause fixes for all children in that
  checkpoint and their direct and transitive dependents. Isolated fixes on
  independent paths outside the checkpoint may proceed.
  For a failed combined review,
  supply `combined_reviewer`, omit the passing `combined_review` and set
  `combined_failure` with the final `head`, the actual positive `round` equal
  to `combined_rounds`, and the affected child IDs in `blockers`. Either
  source can justify a fix without changing a child verdict. A blocked
  prerequisite still prevents downstream fixes. Keep historical findings
  in the ledger and remove resolved attributions from the new snapshot.
- For `checkpoint`, supply `authorized_pr`, passing `precommit` and `explainer`
  SHAs. Once open, set `draft` and supply `ci`. Use `recovery` only for a
  diagnosed correction or cancellation rerun, bound to the proposed SHA.
  If CI on A was cancelled while B advanced locally, set `recovery`,
  `precommit` and `explainer` to A's `ci.head`. Check evidence through A.
  A failure on B does not prevent this rerun. Keep B paused and retain its
  failure for resolution. Never substitute B for A. For a correction after
  failed CI, use the corrected local head. If rebuilding removed the previous
  checkpoint, supply its verified old head as `superseded` for that correction only.
- In `ci`, record `head` from the PR event, `tested` from the actual checkout,
  `jobs` as a reference to the run evidence, `status` (`running`, `passed`,
  `failed`, `cancelled`), `full` for complete required CI and `equivalent`
  for matching SDK scope, configuration, backends and matrix. For a synthetic
  merge, verify both parents against that PR head and current target, then
  supply its SHA as `merge`. A successful merge run may satisfy required PR
  checks but cannot establish SDK reuse on a different commit. Supply
  `local_sdk` on the exact head for missing coverage. Never duplicate equivalent
  successful SDK work or substitute local results for required CI.
- For `complete`, add `combined_reviewer`, `parent_acceptor`, `combined_rounds`,
  and passing head SHAs for `combined_review`, `parent_acceptance`, `merge_clear`
  and every child ID in `criteria`. This is a readiness assessment only.
- Measure `elapsed` in seconds from parent implementation start. Supply half-open
  `[start,end)` offsets for productive `work` and review or CI `waiting`.
  Idle equals elapsed minus the union of work. Overlap is the intersection
  of both unions. Concurrent intervals count once. The example yields 5
  seconds idle and 5 overlapping out of 12. These are simulated measurements.
