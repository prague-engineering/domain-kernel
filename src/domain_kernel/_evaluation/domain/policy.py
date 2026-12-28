"""Fixed measures and exact, explicit thresholds. No implicit automation defaults."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum, auto
from typing import Literal

from domain_kernel._evaluation.domain.codec import Artifact, check, unique
from domain_kernel._evaluation.domain.identifiers import ProbeId
from domain_kernel._evaluation.domain.observations import DetailKind, labels
from domain_kernel._evaluation.domain.results import (
    Counts,
    Error,
    EvidenceCounts,
    ProbeResult,
    Ratio,
    ScoringIssue,
)
from domain_kernel.modeling.domain.enums.definition_kind import DefinitionKind

_SCALE = 10000


class Measure(StrEnum):
    """Ratios available for an explicit minimum."""

    RECALL = "recall"
    PRECISION = "precision"
    SLOT_RECALL = "slot_recall"
    RESOLUTION = "resolution"
    SUPPORT = "support"
    COMPLETENESS = "completeness"


class Verdict(StrEnum):
    """Known failures take precedence over incomplete evidence."""

    FAIL = auto()
    INCOMPLETE = auto()
    PASS = auto()


@dataclass(frozen=True, slots=True, kw_only=True)
class Threshold:
    """Minimum and absolute tolerance in integer basis points."""

    measure: Measure
    minimum_bps: int
    tolerance_bps: int = 0
    kind: DefinitionKind | DetailKind | None = None

    def __post_init__(self) -> None:
        _ = check(record=self)
        if not 0 <= self.tolerance_bps <= self.minimum_bps <= _SCALE:
            raise ValueError("Invalid threshold or tolerance")
        if (self.kind is not None) != (self.measure in (Measure.PRECISION, Measure.SLOT_RECALL)):
            raise ValueError("Require a unit kind only for structural measures")


@dataclass(frozen=True, slots=True, kw_only=True)
class Policy(Artifact):
    """A detached host policy, including all vetoes and required checks."""

    version: str
    thresholds: Sequence[Threshold]
    vetoes: Sequence[Error] = ()
    required_probes: Sequence[ProbeId] = ()
    format: Literal["evaluation.policy.v1"] = field(default="evaluation.policy.v1", init=False)

    def __post_init__(self) -> None:
        labels(self.version)
        object.__setattr__(
            self,
            "thresholds",
            unique(items=self.thresholds, kind=Threshold, key=lambda t: f"{t.measure}/{t.kind}"),
        )
        object.__setattr__(
            self, "vetoes", unique(items=self.vetoes, kind=Error, key=lambda e: e.value)
        )
        object.__setattr__(
            self,
            "required_probes",
            unique(items=self.required_probes, kind=ProbeId, key=lambda p: p.value),
        )
        _ = self.serialize()


@dataclass(frozen=True, slots=True, kw_only=True)
class PolicyInputs:
    """Independent deterministic inputs. Advisory labels have no path into this value."""

    recall: Ratio
    units: tuple[Counts, ...]
    evidence: EvidenceCounts
    probes: tuple[ProbeResult, ...]
    issues: tuple[ScoringIssue, ...]
    unresolved: bool

    def _ratio(self, threshold: Threshold) -> Ratio:
        if threshold.kind:
            row = next(r for r in self.units if r.kind == threshold.kind)
            return row.precision if threshold.measure == Measure.PRECISION else row.recall
        return {
            Measure.RECALL: self.recall,
            Measure.RESOLUTION: self.evidence.in_scope_resolution,
            Measure.SUPPORT: self.evidence.support,
            Measure.COMPLETENESS: self.evidence.complete,
        }[threshold.measure]

    def decide(self, *, policy: Policy | None) -> Verdict | None:
        """A missing denominator or pending label never satisfies a threshold."""
        if not policy or not policy.thresholds:
            return None
        checks = {p.probe: p.passed for p in self.probes}
        if not checks.keys() >= set(policy.required_probes):
            raise ValueError("Unknown required policy probe")
        if any(i.critical or i.error in policy.vetoes for i in self.issues) or any(
            checks[p] is False for p in policy.required_probes
        ):
            return Verdict.FAIL
        pending = self.unresolved or any(checks[p] is None for p in policy.required_probes)
        for t in policy.thresholds:
            row = self._ratio(t)
            if not row.denominator or row.numerator is None:
                pending = True
            elif row.numerator * _SCALE < row.denominator * (t.minimum_bps - t.tolerance_bps):
                return Verdict.FAIL
        return Verdict.INCOMPLETE if pending else Verdict.PASS
