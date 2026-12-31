# Contract: <repo>#<issue> <title>

Status: DRAFT | APPROVED (frozen) · Approved by: <who, when> · Hash: <sha256 of approved text>
Base: <branch>@<sha> · Admission: label `ready-for-agent` (pre-grants implementation, branch push, draft/ready PR)

## Goal
<One sentence: the observable outcome.>

## Acceptance criteria

| ID | Criterion (observable) | Check (command / test path) |
| --- | --- | --- |
| AC-1 | | `<command>` |
| AC-2 | | |
| AC-3 | | |

Source IDs: <issue REQ/AC IDs this contract covers>

## Non-goals
- <explicitly out of scope; reviewer may not raise these>

## Size budget
- Files touched: ≤ <n> · LOC changed (incl. tests): ≤ <n> · Breaker at +50%

## Verification
- Fast checks: `<repo commands>`
- Per-PR gate: <repo commands / CI checks>
- Review roles that apply: <math spec review? engineering review? clean acceptance? batched?>

## Split (only if decomposed)
Parent epic: <#> · Depends on: <sub-issues> · Order: <n>
