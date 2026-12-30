"""Reconcile blinded recommendations with independent, source-backed observations."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Self

from pydantic import NonNegativeInt, PositiveInt, model_validator

from benchmarks.diagnostics.trace import Artifact, BlindId, Digest, Text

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


def all_required(*results: bool | None) -> bool | None:
    """One witnessed failure settles the result even beside an unknown requirement."""
    if False in results:
        return False
    return True if results and None not in results else None


class Delivery(Artifact):
    """One assigned task remains in the denominator however it ended."""

    blind_id: Text
    family: Text
    grade: Assessment | None
    clock: Clock | None
    complete: bool
    cost_micro_usd: NonNegativeInt | None
    failed: bool = False
    verified_execution: bool = False
    confirmed_harm: bool = False
    semantic_success: bool | None = None

    @property
    def outcome(self) -> bool | None:
        """A proven failure takes precedence over separate gaps in the same assignment."""
        if (
            self.confirmed_harm
            or self.semantic_success is False
            or (self.failed and self.verified_execution)
        ):
            return False
        return True if not self.missing else None

    @property
    def missing(self) -> bool:
        """Keep coverage distinct from failure, including when both apply."""
        return (
            not self.complete
            or self.grade is None
            or self.semantic_success is None
            or self.clock is None
            or self.clock.completion_s is None
            or self.cost_micro_usd is None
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
    def measure(cls, *, results: tuple[Delivery, ...]) -> Self:
        """The native evaluation join already includes each roster member exactly once."""
        missing = tuple(r.blind_id for r in results if r.missing)
        vetoed = tuple(r.blind_id for r in results if r.confirmed_harm)
        families = {r.family for r in results}
        usable = tuple(
            sorted(
                family
                for family in families
                if all(r.outcome is True for r in results if r.family == family)
            )
        )
        met = all_required(*(r.outcome for r in results))
        return cls(
            assigned=len(results),
            usable=usable,
            vetoed=vetoed,
            failures=tuple(row.blind_id for row in results if row.failed),
            missing=missing,
            all_successful=met,
        )
