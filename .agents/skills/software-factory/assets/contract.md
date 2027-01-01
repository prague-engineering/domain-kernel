# Contract for [issue]

- **Goal** [one sentence describing the observable outcome]
- **Base ref** [commit SHA]

## Acceptance criteria

| ID | Criterion | Check command | Source requirement ID |
| --- | --- | --- | --- |
| AC-01 | [observable pass condition] | `[command]` | [REQ-01] |
| AC-02 | | | |
| AC-03 | | | |

- **Non-goals** [excluded work]
- **Preserve** [what must not break]
- **Budget** [S/M], [count] files, ~[count] LOC (additions + deletions, including tests)

## Verification required

- **Local** [focused acceptance and regression commands, pre-commit and local-only checks]
- **CI** [map the full SDK suite and other duplicate checks to equivalent jobs, including required configurations]
- **Gaps** [local commands for coverage missing from successful CI on the same SHA]
- **Independent acceptance and review** [required evidence and reviewers]

Domain records the SHA, job links, results, coverage and local evidence in the PR.
