---
name: github-issue-engineering-standards
description: >
  Write, refine, split or review GitHub issues for features, defects and
  dependency maintenance, including security updates and exception removal.
  Choose the issue template, rate readiness out of 10 and identify blockers
  to autonomous implementation.
---

# GitHub Issue Engineering Standard

## Scope

Write an issue that a junior engineer can explain and an implementer can
verify. Choose the [template](#choose-a-template) by the outcome the issue
asks for. Use the same choice when reviewing an existing issue.

Scale the detail to risk. A routine change can fit in a few paragraphs and
a short mapping. Use the same checks for human and generated drafts. Keep
discovery work explicit when a product or design decision is still open.

## Choose a template

- Use the [dependency maintenance template](assets/dependency-maintenance-issue-template.md)
  when the work is to update a dependency, refresh a lockfile, resolve an
  advisory or retire a temporary dependency exception while preserving
  supported behavior. Start with `## Overview`. Explain the affected package,
  consumer, reason, intended result and update trigger. No business scenario
  is required. See [minimatch](https://github.com/prague-engineering/domain-kernel/issues/167)
  for a known cooldown and [Pillow](https://github.com/prague-engineering/domain-kernel/issues/168)
  for a fix still pending at filing.
- Use the [standard implementation template](assets/issue-template.md) for
  features, behavior changes, defects and other engineering work. Start with
  `## Business context and expected behavior` and a concrete real-world
  example. Use a logistics company by default. See the [worked example](references/worked-example.md).

If a dependency update is part of a feature or changes a supported contract,
use the standard template. For example, adding a new document format needs a
user scenario. A separate library update that keeps existing formats working
uses the maintenance template. Keep the [seven-day cooldown](../../../SECURITY.md#dependency-management)
and record unmet release conditions as blockers.

Remove prompts and unused sections. Preserve established identifiers and
project metadata on revision. Both templates use the same requirements,
verification and authority rules.

## Precedence

Follow the authorized task, project requirements and supported contracts,
established conventions, then shared standards. Report conflicts under
[GE-101](../general-engineering-standards/references/agent-workflow.md#ge-101--precedence-and-execution-mode).
Apply the [general engineering standards](../general-engineering-standards/SKILL.md)
and applicable language rules. Use [technical design](../technical-design/SKILL.md)
for consequential decisions. Link to the source of each existing decision.

Use the [glossary](../../../GLOSSARY.md) and [owning contract](../../../docs/architecture/README.md)
for Domain Kernel terminology and behavior. Follow the [issue tracker guidance](../../../docs/agents/issue-tracker.md)
and [triage labels](../../../docs/agents/triage-labels.md). Draft locally unless
the user authorizes publication or edits on GitHub.

## Requirements Specification

Interpret MUST, MUST NOT, SHOULD, SHOULD NOT and MAY according to
[RFC 2119](https://www.rfc-editor.org/rfc/rfc2119) and
[RFC 8174](https://www.rfc-editor.org/rfc/rfc8174) (BCP 14) only in uppercase.
MUST and MUST NOT express obligations and prohibitions. SHOULD and SHOULD NOT
express recommendations. Explain departures and their consequences. MAY
expresses permission. A conditional obligation remains mandatory when its
condition applies.

Use stable `ISS-NNN` identifiers for these engineering rules. Each rule has
a title, requirements and explicit verification criteria. Within an issue,
use its own requirement and acceptance IDs. Cite ISS IDs in review findings.

Follow [GE-119](../general-engineering-standards/references/implementation.md#ge-119--technical-writing)
for precise writing. Adapt the requirement quality and traceability principles
from [NASA Appendix C](https://www.nasa.gov/reference/appendix-c-how-to-write-a-good-requirement/),
[Appendix D](https://www.nasa.gov/reference/appendix-d-requirements-verification-matrix/)
and [ECSS-E-ST-10-06C](https://ecss.nl/standard/ecss-e-st-10-06c-technical-requirements-specification/).
These practices carry no claim of formal compliance.

## Workflow

1. **Research.** Check intent, existing decisions, baseline, affected consumers
   and dependencies. Separate observed facts from proposed behavior.
2. **Explain.** Write the title and the selected opening first. Follow
   [ISS-001](references/issue-specification.md#iss-001--explain-the-change-to-a-new-engineer)
   and explain unfamiliar terms as you go.
3. **Specify.** State the authorized change, boundaries and atomic obligations.
   Resolve consequential design choices or identify the work they block.
   Keep equivalent implementation choices open.
4. **Design the checks.** Connect each obligation to acceptance criteria and
   independent observations. Try to find a wrong implementation that passes.
5. **Review.** Summarize the opening without consulting the technical
   sections. Check its outcome against the requirements and acceptance
   criteria. Verify the sources, coverage, prerequisites and authority.
   Complete the [ambiguity challenge](references/issue-readiness-rubric.md#ambiguity-challenge)
   before scoring. Record which observations would distinguish competing
   interpretations and expose an incorrect implementation.

## References

Read the applicable rules below. For a full readiness review, check all
twelve rules and account for conditional applicability.

| Subject | Rules |
| --- | --- |
| [Issue specification](references/issue-specification.md) | ISS-001–005. Opening, evidence, stable IDs, normative language and scope. |
| [Program design and verification](references/design-and-verification.md) | ISS-006–009. Design choices, effects, acceptance and independent checks. |
| [Readiness and completion evidence](references/readiness-and-evidence.md) | ISS-010–012. Blockers, completion records and execution authority. |

## Issue Readiness and Evaluation Rubric

For scoring and readiness assessments, use the [rubric](references/issue-readiness-rubric.md)
and one [scorecard](assets/issue-scorecard.md) per issue revision. Record
the evidence before calculating the score. The [calculator](scripts/score_issue.py)
checks the marks and reports all holds. See the [example review](references/example-review.md).
For a backlog, report the issue, score, holds and next correction in a summary
table. Keep the underlying evidence available for each issue. Preserve the
distinction between specification quality, readiness and execution authority.

## Completion

For drafting, return the requested issue and identify any decisions or
missing evidence that prevent assignment. For review, report the issue
revision examined, readiness and findings. Give the ISS identifier, relevant
passage or missing condition, plausible consequence and smallest useful
correction. Separate mandatory gaps from recommendations. Do not mark
unverified criteria as passed or imply that a reviewed issue is implemented.
