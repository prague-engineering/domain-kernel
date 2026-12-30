# Issue specification

- [ISS-001 — Explain the change to a new engineer](#iss-001--explain-the-change-to-a-new-engineer)
- [ISS-002 — Establish the source of each decision](#iss-002--establish-the-source-of-each-decision)
- [ISS-003 — Give each obligation a stable identity](#iss-003--give-each-obligation-a-stable-identity)
- [ISS-004 — State conditions and normative strength](#iss-004--state-conditions-and-normative-strength)
- [ISS-005 — Bound the change](#iss-005--bound-the-change)

## ISS-001 — Explain the change to a new engineer

### Requirements

- The title MUST name the change and the affected task or behavior.
- Authors and reviewers MUST [choose the template](../SKILL.md#choose-a-template)
  by scope. The first visible line MUST be the corresponding heading below.
  Preserve hidden tracking markers. Put administrative metadata, detailed
  evidence and checklists after the opening.
- Explain unfamiliar terms at first use. A junior engineer MUST be able to
  follow the opening without consulting another issue or a glossary.

#### Dependency maintenance

Open with `## Overview`. Name the dependency and the tools or runtime
features that use it. Explain why the current version or exception needs
attention and what a successful update will achieve. The opening MUST
state when work can proceed, such as a confirmed fix clearing the cooldown,
or say that it can start now. No user scenario is required.

#### Standard implementation

Open with `## Business context and expected behavior`. Identify who needs
what, how the system works today and why the current result is a problem.
Explain the finished behavior and its essential limits. The opening MUST
include a concrete real-world example with an actor, a specific situation
or input, an action and an observable result. Use a logistics company by
default. Choose another setting when requested or more accurate. This
example is required for internal implementation work too.

### Verification

Check the heading and its position against the requested work. From the
title and opening alone, answer the questions for that template.

- **Dependency maintenance** — Which package affects which consumer? Why
  change it, what should the update achieve and what makes it eligible?
- **Standard implementation** — Who needs the change and why? In the example,
  who does what with which input, and what result do they see?

Fail the relevant check if any answer requires guessing or reading later
sections. Compare the opening with the requirements and acceptance criteria.
Resolve any contradiction or unsupported promise.

### Examples

Illustrative opening for a dependency update awaiting an upstream fix.

> ## Overview
>
> Our optional document tools install Pillow through Docling. A bug in
> Pillow’s image arithmetic can crash the process. Once a fix is available
> and the required files clear the seven-day cooldown, update Pillow and
> remove the temporary exception. Both locked and fresh installations
> should then pass the strict audit.

Illustrative opening for “Verify offline recovery of a delivery policy definition”.

> ## Business context and expected behavior
>
> A driver scans a parcel at 10:02. The recipient signs at 10:07. The
> logistics company defines delivery time as the moment the recipient signs,
> so customer support should report 10:07.
>
> A developer uses Domain Kernel to extract the definition from the policy.
> Before installing an update at a depot with unreliable internet, the
> developer needs to know whether the saved result will still open offline.
> The depot's current checklist covers installation but leaves offline
> recovery untested.
>
> After this change, the check reopens a completed request offline. It
> passes only if the developer gets the saved definition and the policy
> sentence that supports it, with no new model calls. If the company changes
> the rule to use the scan time, the old answer cannot be reused.

## ISS-002 — Establish the source of each decision

### Requirements

- Authors MUST trace each material obligation to authorized intent, an owning
  contract, an applicable standard or an explicit decision. Group common sources.
- Use the reviewed GitHub revision for decisions it states. Historical
  references preserve traceability. If the issue relies on another document
  for a material detail, verify that detail before awarding a pass.
- Authors MUST support claims about existing behavior with inspectable evidence
  at an identified revision, such as a reproducer, test or code path. Put the
  citations after the opening. Distinguish observations, proposed changes,
  assumptions and unresolved decisions.
- Authors MUST NOT treat generated text, an example, a convenient default or
  an implementation accident as approval. Report conflicts under GE-101.

### Verification

Follow each source to the relevant clause or observation. Check versions,
limits and defaults against it. Flag an inaccessible source, an unresolved
conflict or a choice with no authority. A link to an entire repository alone
does not establish the claim.

## ISS-003 — Give each obligation a stable identity

### Requirements

- Each independently decidable obligation MUST have a unique, stable ID within
  its issue. Each acceptance criterion MUST have its own stable ID.
  Reuse established IDs. For new ones use `REQ-01`, `AC-01` and so on.
- Authors MUST preserve IDs through reordering and clarification. They MUST NOT
  reuse retired IDs. Qualify cross-issue references with the backlog ID or issue.
- When splitting or replacing an obligation, retain its original reference,
  record its successors and update affected criteria and dependencies.

### Verification

Try to satisfy one clause while violating another. If the two need separate
verdicts, give them separate IDs. Resolve every reference to one definition
and compare amended IDs with the preceding revision.

## ISS-004 — State conditions and normative strength

### Requirements

- For each new requirement, authors MUST name the responsible component or
  actor, applicable conditions and a single observable outcome or constraint.
  Authors MUST use a BCP 14 keyword at the intended strength.
- Authors MUST specify the scope of exceptions and the units, bounds and
  tolerances needed to decide compliance. Missing product decisions stay open.
- Examples and rationale MUST NOT silently add obligations. Preserve the
  original force of external requirements.

### Verification

For each statement, identify when it applies and what would violate it.
For a limit, determine the outcome at the limit and just beyond it. Reject
undefined terms such as “quickly” or “gracefully” when they decide acceptance.
Check that a recommendation or permission has not become a mandatory test.

## ISS-005 — Bound the change

### Requirements

- The issue MUST identify the affected entry points, deliverables and
  consumers, the guarantees at risk that must remain intact and adjacent
  work excluded from scope.
- For a change to an existing guarantee, the issue MUST name the authorized
  difference and affected compatibility or migration obligations.

### Verification

Identify one observable change and the closest behavior that must stay the
same, where one exists. Account for each affected consumer. Check any
compatibility exception against its source and scope.
