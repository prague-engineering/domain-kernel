# Example change explainer

**Example only.** This retrospective illustrates the [template](../.agents/skills/software-factory/assets/change-explainer.md)
using [issue #89](https://github.com/prague-engineering/domain-kernel/issues/89)
and [merged PR #159](https://github.com/prague-engineering/domain-kernel/pull/159).
The [design](evidence/dk1-017-scoring-design.md) and
[verification record](evidence/dk1-017-scoring.md) document the original work.
Start every PR description at the heading below, except for the
[two temporary exceptions](../CONTRIBUTING.md#temporary-explainer-exceptions).

## Change explainer — DK1-017 · PR #159

**In one sentence:** A buyer can compare two ways of recording an order and give both credit for the same facts, even when one uses fields and the other uses events.

### Where this fits

The evaluation tools already saved what a reader saw. This step lets a team
grade a saved answer offline and reproduce the grade after a correction.

### The problem before

A buyer wants to know whether a shipment arrived on time. One answer puts
the promised and actual dates on the order. Another describes a promise
and a receipt separately. Counting records alone cannot tell the buyer
whether both answers recovered the order number and both dates.

### Scenario: before vs after

- **Before:** For order 27, a reviewer manually matches the two date fields
  to a promise on 12 May and a receipt on 15 May.
- **After:** Both approved forms score 3/3 for the facts. Enter the receipt
  twice and the score stays at 3/3, but only three of four records earn credit.

### Key concepts

- **Recall** measures how many required facts the answer recovered.
- **Precision** measures how many submitted items of a given kind earned credit.

### How it works

1. The host supplies the saved answer, supporting passages and an approved
   interpretation of how the answer represents the order.
2. The scorer matches each fact once and checks which order the receipt belongs to.
3. The report separates missed facts, duplicate items and evidence problems.
   A corrected judgment links back to the earlier grade.

### What it does NOT do

It does not run a model, select an interpretation or set a passing threshold.

### What you can now rely on

- **Guarantees:** A repeated receipt cannot make up for a missing promise.
- **Assumptions:** The host supplies an approved interpretation and the exact saved answer.
- **When an assumption breaks:** The scorer rejects a changed answer that no longer matches its recorded identity.

### How it was checked

- **Shown:** The [order tests](../tests/unit/evaluation/test_scoring.py) compare both
  forms, reorder records and add duplicate receipts. The team ran 121 evaluation
  and procurement tests with networking disabled.
- **Not covered:** The tests used synthetic and development examples. They did
  not measure how well a live model reads a customer's orders.
- **Confidence:** The results support repeatable grading on the tested inputs.

### Decisions made during the issue

| Decision | Chosen | Rejected alternative | Why |
| --- | --- | --- | --- |
| Grading | Use one approved interpretation per answer | Combine the best matches from several interpretations | Mixing interpretations could reward an answer that satisfies none of them. |
| Corrections | Keep linked grades | Overwrite the old grade | A reviewer needs to reproduce the original decision after a correction. |

### Decision needed from a maintainer

None. The change has merged.

**Follow-ups:** [#90](https://github.com/prague-engineering/domain-kernel/issues/90) covers execution and automation defaults.
