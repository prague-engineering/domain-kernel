"""Validate grading independently, then verify every reference against a prepared case."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

from domain_kernel._evaluation.application.cases import PreparedCase
from domain_kernel._evaluation.domain.alternatives import Alternative
from domain_kernel._evaluation.domain.codec import Artifact, canonical, check, unique
from domain_kernel._evaluation.domain.identifiers import CaseId, ObservableId
from domain_kernel._evaluation.domain.observables import Observable, Probe, ProbeKind, Rubric
from domain_kernel._evaluation.domain.sources import Locator, SourcePin, locate_lines
from domain_kernel.shared.hashing import Hashing
from domain_kernel.shared.identifiers.content_hash import ContentHash


class Outcome(StrEnum):
    """What a consumer should deliver for this case."""

    FACTS = "facts"
    ABSTENTION = "abstention"


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class Expectations(Artifact):
    """A private answer key validated without access to any source or model."""

    required: Sequence[Observable]
    alternatives: Sequence[Alternative]
    probes: Sequence[Probe]
    rubric: Rubric
    outcome: Outcome = Outcome.FACTS
    out_of_scope: Sequence[ObservableId] = ()
    format: Literal["evaluation.expectations.v1"] = field(
        default="evaluation.expectations.v1", init=False
    )

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "required",
            unique(items=self.required, kind=Observable, key=lambda fact: fact.id.value),
        )
        object.__setattr__(
            self,
            "alternatives",
            unique(items=self.alternatives, kind=Alternative, key=lambda item: item.id.value),
        )
        object.__setattr__(
            self, "probes", unique(items=self.probes, kind=Probe, key=lambda item: item.id.value)
        )
        object.__setattr__(
            self,
            "out_of_scope",
            unique(items=self.out_of_scope, kind=ObservableId, key=lambda item: item.value),
        )
        _ = self.serialize()
        required = {fact.id for fact in self.required}
        if bool(required) != (self.outcome is Outcome.FACTS) or bool(required) != bool(
            self.alternatives
        ):
            raise ValueError(
                "Require complete alternatives for facts or explicit abstention without facts"
            )
        if required.intersection(self.out_of_scope):
            raise ValueError("Required fact is out of scope")
        groups = [group.id for fact in self.required for group in fact.witnesses]
        if len(set(groups)) != len(groups):
            raise ValueError("Duplicate witness group identity")
        if any(not required.issuperset(probe.roles) for probe in self.probes):
            raise ValueError("Unknown probe role")
        for arm in self.alternatives:
            self._check_mapping(arm=arm, required=required)

    def _check_mapping(self, *, arm: Alternative, required: set[ObservableId]) -> None:
        if {item.observable for item in arm.assignments} != required:
            raise ValueError(
                "Each alternative must cover precisely the shared observable inventory"
            )
        for probe in self.probes:
            if probe.kind is ProbeKind.MUST_DIFFER:
                parts = [
                    (item.slot, item.role)
                    for item in arm.assignments
                    if item.observable in probe.roles
                ]
                if len(set(parts)) != len(parts):
                    raise ValueError("Distinct roles cannot share one model part")

    @property
    def required_denominator(self) -> int | None:
        """Leave recall undefined when no positive fact is required."""
        return len(self.required) or None

    def bind(self, *, case: PreparedCase) -> "BoundExpectations":
        """Recompute all passage coordinates without consulting host bindings."""
        questions = {item.id for item in case.case.questions}
        if any(item.question not in questions for item in (*self.required, *self.probes)):
            raise ValueError("Unknown competency question")
        requested: dict[SourcePin, set[Locator]] = {}
        for fact in self.required:
            for group in fact.witnesses:
                for locator in group.members:
                    requested.setdefault(locator.pin, set()).add(locator)
        for source, text in zip(case.case.sources, case.input.sources, strict=True):
            if witnesses := requested.pop(source.pin, None):
                resolved = locate_lines(
                    pin=source.pin,
                    parser=case.input.parser,
                    text=text,
                    lines={item.line for item in witnesses},
                )
                if resolved != witnesses:
                    raise ValueError("Evidence capture or record mismatch")
        if requested:
            raise ValueError("Unknown evidence source or revision")
        return BoundExpectations(case_id=case.case.id, expectations=self)


@dataclass(frozen=True, slots=True, kw_only=True)
class ScoringManifest(Artifact):
    """Identify the exact revisions for later scoring independently of the reader."""

    case_id: CaseId
    case_revision: ContentHash
    input_digest: ContentHash
    expectation_digest: ContentHash
    rubric_digest: ContentHash
    format: Literal["evaluation.manifest.v1"] = field(default="evaluation.manifest.v1", init=False)

    def __post_init__(self) -> None:
        _ = check(record=self)


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class BoundExpectations(Artifact):
    """Private case-specific answer bytes, reusable across compatible input corrections."""

    case_id: CaseId
    expectations: Expectations
    format: Literal["evaluation.key.v1"] = field(default="evaluation.key.v1", init=False)

    def __post_init__(self) -> None:
        _ = self.serialize()

    def manifest(self, *, case: PreparedCase) -> ScoringManifest:
        """Verify even reopened coordinates against the exact input before associating them."""
        if self.expectations.bind(case=case) != self:
            raise ValueError("Key belongs to another case")
        return ScoringManifest(
            case_id=self.case_id,
            case_revision=case.case.digest,
            input_digest=case.input.digest,
            expectation_digest=self.digest,
            rubric_digest=Hashing.hash_bytes(content=canonical(record=self.expectations.rubric)),
        )
