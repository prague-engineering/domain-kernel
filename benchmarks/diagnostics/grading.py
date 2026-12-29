"""Judge anonymous work, record task clocks and apply precommitted vetoes."""

from __future__ import annotations

from math import log, sqrt
from typing import TYPE_CHECKING, Literal, Self

from pydantic import NonNegativeInt, PositiveInt, model_validator

from benchmarks.diagnostics.trace import Artifact, BlindId, Digest, Text

if TYPE_CHECKING:
    from benchmarks.diagnostics.protocol import Rule

type Activity = Literal[
    "search", "inspection", "omission", "correction", "clarification", "confirmation", "waiting"
]
type Interval = tuple[Activity, NonNegativeInt, PositiveInt]


def active_seconds(intervals: tuple[Interval, ...]) -> int:
    """Count active time in a contiguous partition from task start."""
    stop = 0
    active = 0
    for activity, start, end in intervals:
        if start != stop or end <= start:
            raise ValueError("Intervals overlap or omit task time")
        if activity != "waiting":
            active += end - start
        stop = end
    return active


class Clock(Artifact):
    """Integer seconds relative to the independent start signal."""

    setup_s: NonNegativeInt
    training_s: NonNegativeInt
    intervals: tuple[Interval, ...]
    end: Literal["confirmed", "timeout", "failed", "abandoned", "censored"]
    stop_s: NonNegativeInt

    @model_validator(mode="after")
    def check(self) -> Self:
        """Count each second once, including final confirmation."""
        _ = active_seconds(self.intervals)
        if self.stop_s != (self.intervals[-1][2] if self.intervals else 0):
            raise ValueError("Clock disagrees with observed stop")
        if self.end == "confirmed" and (
            not self.intervals or self.intervals[-1][0] != "confirmation"
        ):
            raise ValueError("Missing confirmation")
        return self

    @property
    def completion_s(self) -> int | None:
        """Leave censored times unavailable."""
        return self.stop_s if self.end == "confirmed" else None

    @property
    def waiting_s(self) -> int:
        """Elapsed time includes waits."""
        return self.stop_s - active_seconds(self.intervals)

    @property
    def correction_seconds(self) -> int:
        """Count actual edit time separately from all other active work."""
        return sum(
            end - start for activity, start, end in self.intervals if activity == "correction"
        )

    @property
    def correction_count(self) -> int:
        """Adjacent recorded intervals form one continuous editing episode."""
        return sum(
            activity == "correction" and (i == 0 or self.intervals[i - 1][0] != "correction")
            for i, (activity, _, _) in enumerate(self.intervals)
        )

    def after_handoff(self, handoff_ns: int) -> bool:
        """Source work can overlap SDK work. An answer must exist before acting on it."""
        return all(
            start * 1_000_000_000 >= handoff_ns
            for activity, start, _ in self.intervals
            if activity in ("omission", "correction", "confirmation")
        )

    def within(self, rule: Rule) -> bool:
        """Apply inclusive limits for each task, including manual work."""
        return (
            self.end == "confirmed"
            and self.stop_s <= rule.elapsed_s
            and active_seconds(self.intervals) <= rule.active_s
            and self.correction_seconds <= rule.correction_s
            and self.correction_count <= rule.max_corrections
        )


class Assessment(Artifact):
    """Preserve distinct checkpoint findings even after human correction."""

    omitted: tuple[Text, ...]
    critical: tuple[Text, ...]
    integrity_regression: bool
    unsupported_consequential: bool
    reviewed_gaps: tuple[Text, ...]
    failed_probes: tuple[Text, ...]
    unsupported: tuple[Text, ...]

    def common(self, other: Self) -> Self:
        """Keep agreed findings independently of any remaining disagreement."""
        return type(self)(
            omitted=tuple(x for x in self.omitted if x in other.omitted),
            critical=tuple(x for x in self.critical if x in other.critical),
            reviewed_gaps=tuple(x for x in self.reviewed_gaps if x in other.reviewed_gaps),
            failed_probes=tuple(x for x in self.failed_probes if x in other.failed_probes),
            unsupported=tuple(x for x in self.unsupported if x in other.unsupported),
            integrity_regression=self.integrity_regression and other.integrity_regression,
            unsupported_consequential=self.unsupported_consequential
            and other.unsupported_consequential,
        )

    def veto(self, rule: Rule) -> bool:
        """Evaluate confirmed handoff omissions and later gaps at their own signed checkpoints."""
        return bool(
            self.critical
            or self.integrity_regression
            or self.unsupported_consequential
            or _critical(self.omitted, rule.critical_omissions)
            or _critical(self.reviewed_gaps, rule.critical_reviewed_gaps)
        )


def _critical(observed: tuple[str, ...], signed: tuple[str, ...]) -> bool:
    names = {name.strip().casefold() for name in signed}
    return any(name.strip().casefold() in names for name in observed)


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

    def check_seal(self, expires_at: int) -> None:
        """Check each judgment against the authorized blind window."""
        if self.arm_access_at is not None and self.arm_access_at < expires_at:
            raise ValueError("Arm identity exposed during study")
        if self.sealed_at >= expires_at:
            raise ValueError("Judgment outside authorized window")


class Panel(Artifact):
    """Allocation and access records held outside the anonymous scoring packet."""

    blind_id: BlindId
    output_digest: Digest
    authors: tuple[Text, ...]
    qualified: tuple[Text, ...]
    consequential: bool
    ambiguous: bool

    def consensus(self, *, initial: tuple[Vote, ...], after: int = 0) -> Assessment:
        """Authenticate the initial panel before retaining any shared findings."""
        required = 2 if self.consequential or self.ambiguous else 1
        if not self.authors or len(initial) != required:
            raise ValueError("Incomplete independent grades")
        last_seal = max(v.sealed_at for v in initial)
        involved = {author.strip().casefold() for author in self.authors}
        for vote in initial:
            if vote.sealed_at <= after:
                raise ValueError("Preexisting judgment")
            self._verify(vote, involved)
            if vote.peer_access_at is not None and vote.peer_access_at <= last_seal:
                raise ValueError("Prior access to a peer grade")
        return initial[0].assessment.common(initial[-1].assessment)

    def resolve(
        self, *, initial: tuple[Vote, ...], resolution: Vote | None = None, after: int = 0
    ) -> Assessment:
        """Resolve disputed findings only. Keep both initial records."""
        agreed = self.consensus(initial=initial, after=after)
        last_seal = max(v.sealed_at for v in initial)
        final_seal = max(last_seal, resolution.sealed_at) if resolution else last_seal
        if any(v.arm_access_at is not None and v.arm_access_at <= final_seal for v in initial):
            raise ValueError("Require independent blind review through the last seal")
        first = initial[0].assessment
        if all(v.assessment == first for v in initial):
            if resolution:
                raise ValueError("Cannot override agreement")
            return first
        if resolution is None:
            raise ValueError("Withhold pending adjudication")
        involved = {name.strip().casefold() for name in self.authors}
        involved.update(v.reviewer.strip().casefold() for v in initial)
        self._verify(resolution, involved)
        if (
            resolution.peer_access_at is None
            or not last_seal < resolution.peer_access_at <= resolution.sealed_at
        ):
            raise ValueError("Adjudicate after independent sealing")
        if agreed.common(resolution.assessment) != agreed:
            raise ValueError("Cannot retract agreed findings during adjudication")
        return resolution.assessment

    def _verify(self, vote: Vote, involved: set[str]) -> None:
        identity = vote.reviewer.strip().casefold()
        if (
            identity in involved
            or vote.reviewer not in self.qualified
            or vote.blind_id != self.blind_id
            or vote.output_digest != self.output_digest
            or (vote.arm_access_at is not None and vote.arm_access_at <= vote.sealed_at)
        ):
            raise ValueError("Require independent qualified blind judgment")
        involved.add(identity)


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

    def usable(self, rule: Rule) -> bool:
        """Require complete reviewed support, consumer answers and a measured clock."""
        return bool(
            self.complete
            and self.cost_micro_usd is not None
            and self.clock
            and self.clock.within(rule)
            and self.grade
            and not self.confirmed_harm
            and not self.grade.veto(rule)
            and not self.grade.reviewed_gaps
            and not self.grade.failed_probes
            and not self.grade.unsupported
        )


class Summary(Artifact):
    """Assess one arm of one profile, without selecting a method."""

    assigned: int
    usable: tuple[str, ...]
    vetoed: tuple[str, ...]
    failures: tuple[str, ...]
    missing: tuple[str, ...]
    minimum_met: bool | None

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
                    key in by_id and by_id[key].usable(rule)
                    for key, value in assigned.items()
                    if value == family
                )
            )
        )
        met = (
            False
            if vetoed
            else None
            if missing
            else len(usable) / len(families) >= rule.minimum_usable
        )
        return cls(
            assigned=len(families),
            usable=usable,
            vetoed=vetoed,
            failures=tuple(row.blind_id for row in results if row.failed),
            missing=missing,
            minimum_met=met,
        )


def paired_interval(*, differences: tuple[int, ...], rule: Rule) -> tuple[float, float] | None:
    """Bound paired family differences in [-1,1]. Withhold imprecise comparisons."""
    if not differences or any(value not in (-1, 0, 1) for value in differences):
        raise ValueError("Expected paired binary differences")
    width = sqrt(2 * log(2 / (1 - rule.confidence)) / len(differences))
    if width > rule.half_width:
        return None
    mean = sum(differences) / len(differences)
    return max(-1, mean - width), min(1, mean + width)
