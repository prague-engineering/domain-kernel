## Overview

[Name the dependency, the affected tools or runtime features and the reason
for the update. Explain what will change, how to tell it worked and when
work can start. If a fix is unavailable, state what must happen first.]

## Affected versions and timing

- **Current state** — [Link the reviewed revision, dependency paths and
  advisory or release notice. Identify unaffected versions to preserve.]
- **Target** — [Identify a compatible release and supporting evidence.
  If no fix is available, link the upstream source to recheck.]
- **Earliest update** — [Give a UTC time only when verified. Allow seven
  full days after upload for every selected registry artifact, including
  transitive dependencies. Link the timestamps and recheck before updating.
  Missing dates or a pending release keep the update on hold.]

## Scope

<!-- Give each obligation its own ID and use MUST or MUST NOT. Add or remove
paired requirements and checks as needed. Omit exception cleanup if none applies. -->

- **REQ-01** — [Identify the affected manifests, overrides and lockfiles.
  Specify the package manager, supported versions and policy checks to keep.]
- **REQ-02** — [Identify the temporary exception to retire, including workflow
  permissions, scripts, tests and inventory entries. Preserve shared controls
  still in use. Link related work and state what stays out of scope.]

## Verification

- [ ] **AC-01 (REQ-01)** — [Give the commands and expected results for a
  locked or frozen install, dependency tree and affected regression tests.
  Verify all affected paths use eligible versions and unrelated consumers
  remain compatible. Cover fresh installations where applicable.]
- [ ] **AC-02 (REQ-02)** — [Verify strict audits pass without a waiver and an
  unresolved finding still fails the check. Identify where to observe both.]

## Readiness and authority

[Record prerequisites, outstanding decisions and authorization separately.
Tracking an update grants no exception, implementation or merge authority.]

Record the tested revision, procedure, results for each criterion, review
evidence and CI links on the PR. Confirm the result on main and flag remaining
blockers before closing.
