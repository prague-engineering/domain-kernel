# Review: <repo>#<issue> · PR #<n> · Round <0|1|2> · Head <sha>

Inputs allowed: frozen contract, PR diff (round 2: only the diff since last review), check/CI results.
Inputs not allowed: earlier review prose, implementer narrative.

## Check results

| Check | Command | Result |
| --- | --- | --- |

## Acceptance criteria

| ID | Met? | Evidence |
| --- | --- | --- |

## BLOCKERS

Only: violates AC-n, real correctness/security bug, regression. Cite AC-n or the bug.

| # | AC / bug | Location | What fails | Minimal fix direction |
| --- | --- | --- | --- | --- |

## FOLLOW-UPS

Everything else. Not fixed in this PR.

| # | Location | Note |
| --- | --- | --- |

## Round 2 only

| Prior blocker | Resolved? | Evidence |
| --- | --- | --- |

Regressions introduced by the new diff: <none | list as BLOCKERS>

## Verdict

PASS (no BLOCKER) | FIX (BLOCKERS listed) | ESCALATE (contract wrong/ambiguous, or breaker tripped)
Diff size vs budget: <LOC / files> vs <budget>
