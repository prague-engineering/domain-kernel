"""Reconcile blinded recommendations with independent, source-backed observations."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Self

from pydantic import NonNegativeInt, PositiveInt, model_validator

from benchmarks.diagnostics.trace import Artifact, BlindId, Digest, Text

if TYPE_CHECKING:
    from benchmarks.diagnostics.protocol import Rule

type Item = tuple[Text, Text]


class Clock(Artifact):
    """Elapsed seconds include observed waits. Unfinished runs have no completion time."""

    setup_s: NonNegativeInt
    waiting_s: NonNegativeInt
    stop_s: NonNegativeInt
    end: Literal["complete", "timeout", "failed", "cancelled", "abandoned", "ineligible"]

    @model_validator(mode="after")
    def check(self) -> Self:
        """Reject a wait that could not fit in the measured interval."""
        if self.waiting_s > self.stop_s:
            raise ValueError("Waiting exceeds task time")
        return self

    @property
    def completion_s(self) -> int | None:
        """Keep partial elapsed time separate from successful completion."""
        return self.stop_s if self.end == "complete" else None


class Assessment(Artifact):
    """Preserve distinct checkpoint findings even after human correction."""

    omitted: tuple[Text, ...]
    critical: tuple[Text, ...]
    integrity_regression: bool
    unsupported_consequential: bool
    reviewed_gaps: tuple[Text, ...]
    failed_probes: tuple[Text, ...]
    unsupported: tuple[Text, ...]

    def labels(self) -> frozenset[Item]:
        """Signed decisions address one attribute and observable, never a whole case."""
        return frozenset(
            (field, value)
            for field, values in (
                ("omitted", self.omitted),
                ("critical", self.critical),
                ("reviewed_gaps", self.reviewed_gaps),
                ("failed_probes", self.failed_probes),
                ("unsupported", self.unsupported),
                ("integrity_regression", ("*",) if self.integrity_regression else ()),
                ("unsupported_consequential", ("*",) if self.unsupported_consequential else ()),
            )
            for value in values
        )

    def without(self, disputed: frozenset[Item]) -> Self:
        """Withhold only the disputed findings from the checked record."""
        return type(self)(
            omitted=tuple(x for x in self.omitted if ("omitted", x) not in disputed),
            critical=tuple(x for x in self.critical if ("critical", x) not in disputed),
            reviewed_gaps=tuple(
                x for x in self.reviewed_gaps if ("reviewed_gaps", x) not in disputed
            ),
            failed_probes=tuple(
                x for x in self.failed_probes if ("failed_probes", x) not in disputed
            ),
            unsupported=tuple(x for x in self.unsupported if ("unsupported", x) not in disputed),
            integrity_regression=self.integrity_regression
            and ("integrity_regression", "*") not in disputed,
            unsupported_consequential=self.unsupported_consequential
            and ("unsupported_consequential", "*") not in disputed,
        )

    def veto(self, rule: Rule) -> bool:
        """A confirmed critical error is disqualifying even after a later correction."""
        return bool(
            self.critical
            or self.integrity_regression
            or self.unsupported_consequential
            or set(self.omitted).intersection(rule.critical_omissions)
        )


class Vote(Artifact):
    """Private initial record or reasoned adjudication, tied to the blind submission."""

    reviewer: Text
    blind_id: BlindId
    output_digest: Digest
    sealed_at: PositiveInt
    arm_access_at: PositiveInt | None
    peer_access_at: PositiveInt | None
    assessment: Assessment
    rationale: Text
    dispute: Item | None = None
    reference: Digest | None = None


@dataclass(frozen=True, slots=True)
class Review:
    """Only the independently checked facts can be confirmed. Recommendations can challenge."""

    confirmed: Assessment
    pending: frozenset[Item]
    invalid_resolution: bool

    def settled(self, observable: str, roster: frozenset[str]) -> bool:
        """A category such as reversal is not an observable identifier."""
        return all(
            field == "reviewed_gaps"
            or (field != "critical" and name in roster and name != observable)
            for field, name in self.pending
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class CheckContext:
    """Independent host observations and the approved checks for this blind packet."""

    graders: tuple[str, str]
    maintainer: str
    authors: tuple[str, ...]
    blind_id: str
    output: str
    reference: str
    decision: str | None
    screened: int
    expires: int


def reconcile_checks(
    *,
    initial: tuple[Vote, ...],
    resolution: Vote | None,
    checked: Assessment,
    context: CheckContext,
) -> Review:
    """A trusted host binds the source check and any separate maintainer decision."""
    last = max((v.sealed_at for v in initial), default=0)
    excluded = {s.strip().casefold() for s in context.authors}

    def valid(v: Vote) -> bool:
        return (
            v.blind_id == context.blind_id
            and v.output_digest == context.output
            and context.screened < v.sealed_at < context.expires
            and (v.arm_access_at is None or v.arm_access_at >= context.expires)
            and v.reviewer.strip().casefold() not in excluded
        )

    if (
        len(initial) != len(context.graders)
        or {v.reviewer for v in initial} != set(context.graders)
        or any(
            not valid(v)
            or v.dispute is not None
            or (v.peer_access_at is not None and v.peer_access_at <= last)
            for v in initial
        )
    ):
        raise ValueError("Invalid or missing independent blind checks")
    first, second = (v.assessment.labels() for v in initial)
    facts = checked.labels()
    pending = (first ^ facts) | (second ^ facts)
    invalid = resolution is not None or context.decision is not None
    if resolution is not None:
        item = resolution.dispute
        # Both adding and removing findings outside the named dispute are forbidden.
        if (
            item in pending
            and valid(resolution)
            and resolution.reviewer == context.maintainer
            and context.maintainer.strip().casefold()
            not in {g.strip().casefold() for g in context.graders}
            and resolution.peer_access_at is not None
            and last < resolution.peer_access_at <= resolution.sealed_at
            and resolution.reference == context.reference
            and resolution.digest() == context.decision
            and resolution.assessment.labels() == ((first - {item}) | (facts & {item}))
        ):
            pending = pending - {item}
            invalid = False
    return Review(checked.without(pending), pending, invalid)


class Delivery(Artifact):
    """One assigned task remains in the denominator however it ended."""

    blind_id: Text
    family: Text
    grade: Assessment | None
    clock: Clock | None
    complete: bool
    cost_micro_usd: NonNegativeInt | None
    failed: bool = False
    confirmed_harm: bool = False
    semantic_success: bool = True

    def successful(self, rule: Rule) -> bool:
        """Corrections can never upgrade the original automated handoff."""
        return bool(
            self.complete
            and self.semantic_success
            and self.grade
            and not self.confirmed_harm
            and not self.grade.veto(rule)
            and not self.grade.labels()
        )


class Summary(Artifact):
    """Assess one arm of one profile, without selecting a method."""

    assigned: int
    usable: tuple[str, ...]
    vetoed: tuple[str, ...]
    failures: tuple[str, ...]
    missing: tuple[str, ...]
    all_successful: bool | None

    @classmethod
    def measure(
        cls, *, rule: Rule, assigned: dict[str, str], results: tuple[Delivery, ...]
    ) -> Self:
        """Reconcile a sealed assignment index. An absent row never improves a rate."""
        by_id = {row.blind_id: row for row in results}
        if (
            not assigned
            or len(by_id) != len(results)
            or any(assigned.get(row.blind_id) != row.family for row in results)
        ):
            raise ValueError("Unexpected or duplicate assignment")
        missing = tuple(
            key
            for key in assigned
            if key not in by_id
            or not by_id[key].complete
            or by_id[key].grade is None
            or (clock := by_id[key].clock) is None
            or clock.completion_s is None
            or by_id[key].cost_micro_usd is None
        )
        vetoed = tuple(
            row.blind_id
            for row in results
            if row.confirmed_harm or (row.grade and row.grade.veto(rule))
        )
        families = set(assigned.values())
        usable = tuple(
            sorted(
                family
                for family in families
                if all(
                    key in by_id and by_id[key].successful(rule)
                    for key, value in assigned.items()
                    if value == family
                )
            )
        )
        met = False if vetoed else None if missing else len(usable) == len(families)
        return cls(
            assigned=len(assigned),
            usable=usable,
            vetoed=vetoed,
            failures=tuple(row.blind_id for row in results if row.failed),
            missing=missing,
            all_successful=met,
        )
