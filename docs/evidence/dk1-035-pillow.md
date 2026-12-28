# Temporary Pillow exception for PR #160

On 28 December 2026 the maintainer approved the limits used in
[#159](dk1-017-scoring.md#temporary-pillow-disposition-for-pr-159) for
[#160](https://github.com/prague-engineering/domain-kernel/pull/160).
The [initial locked audit](https://github.com/prague-engineering/domain-kernel/actions/runs/52302714616/job/161753290078)
reported one finding, [GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9)
in Pillow 13.0.0. [PyPI](https://pypi.org/project/pillow/) still listed
13.0.0 as the latest release. The [OSV record](https://osv.dev/vulnerability/GHSA-rr9w-vmjp-9cg9)
matched the reviewed revision of 22 December and listed no fix. An ImageMath
operation can still terminate a process. The exception permits verification
with controlled CI inputs while this risk remains.

The [locked audit](../../development/audit_locked.sh) requires SDK 0.1.0a1,
the same repository, branch `feat/107-connected-proposal-admission` and
`main` at `def942e850798c9266359a6f4f7721b4636cd1d7`. It covers this PR and
the first CI attempt on a GitHub-confirmed merge from that base. Local
audits, other PRs, unrelated pushes, tags, schedules and manual runs remain
strict.

The [installation audit](../../development/consumer_install/pillow.py)
requires approval for the tested revision. It retains the finding for
transitive Pillow 13.0.0 in the six existing document profiles. Any other
finding blocks the check. The seven-day dependency cooldown still applies.

The exception expires at 00:00 UTC on 7 January 2027. A newer release, a
fix, a changed advisory or missing evidence ends it earlier. Remove the
exception and repeat both audits when ordinary enforcement resumes.
The [scope tests](../../tests/unit/tooling/test_pillow_exception.py)
cover the permitted cases and refusals.
