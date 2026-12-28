# Temporary Pillow exception for PR #162

On 28 December 2026 the maintainer approved the
[limits used for #161](dk1-003-qualification.md#temporary-pillow-disposition-for-pr-161)
for [#162](https://github.com/prague-engineering/domain-kernel/pull/162).
The [initial PR audit](https://github.com/prague-engineering/domain-kernel/actions/runs/52351092525/job/161918653582)
and a strict local audit both reported
[GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9)
in Pillow 13.0.0. [PyPI](https://pypi.org/project/pillow/) still listed
13.0.0 as the latest release and [OSV](https://osv.dev/vulnerability/GHSA-rr9w-vmjp-9cg9)
listed no fixed version. The maintainer accepted the ImageMath process
crash risk for controlled CI inputs while a fix is unavailable.

The [locked audit](../../development/audit_locked.sh) covers SDK 0.1.0a1 on
the same-repository branch `feat/78-verified-sqlite-restore` in PR #162
against `main` at `56d28f62f1995508043411180f7a4ad80b3ac0fb`. It also
covers the first CI attempt on a confirmed merge of that PR from that base.
Other PRs, unrelated pushes, local audits, schedules, manual runs and tags
remain strict. Dependency pins and the seven-day cooldown remain unchanged.

The [installation checks](../../development/consumer_install/pillow.py)
require the #162 audit output for the tested revision. Only transitive
Pillow 13.0.0 qualifies in `documents`, `documents-specialty`,
`documents+documents-specialty`, `documents+documents-media`,
`documents+inference` and `combined`. The reports retain the finding.
Other findings still block.

The exception expires at 00:00 UTC on 7 January 2027. A new release,
an advisory change or missing evidence ends it earlier. Remove the
exception and repeat both audits when ordinary enforcement resumes.
The [scope tests](../../tests/unit/tooling/test_pillow_exception.py)
exercise the event, branch, revision, expiry and installation limits.
