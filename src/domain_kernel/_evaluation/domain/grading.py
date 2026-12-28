"""Private, explicitly approved interpretation of a case and its structural alternatives."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from domain_kernel._evaluation.domain.codec import Artifact, check, texts, unique
from domain_kernel._evaluation.domain.identifiers import (
    AlternativeId,
    ObservableId,
    ProbeId,
    SlotId,
)
from domain_kernel._evaluation.domain.observables import Observable
from domain_kernel._evaluation.domain.observations import DetailKind, Fact, labels
from domain_kernel._evaluation.domain.sources import Locator
from domain_kernel.discovery.domain.identifiers.question_id import QuestionId
from domain_kernel.modeling.domain.enums.definition_kind import DefinitionKind


@dataclass(frozen=True, slots=True, kw_only=True)
class Meaning:
    """Canonical assertion and the only approved alternate spellings for one fact."""

    observable: ObservableId
    fact: Fact
    synonyms: Sequence[Fact] = ()
    date: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "synonyms", tuple(self.synonyms))
        _ = check(record=self)


@dataclass(frozen=True, slots=True, kw_only=True)
class Extra:
    """An independently supported unit outside the required graph."""

    name: str
    kind: DefinitionKind | DetailKind
    part: str
    fact: Fact
    evidence: Observable
    source: str | None = None
    target: str | None = None

    def __post_init__(self) -> None:
        _ = check(record=self)
        labels(self.name, self.part)
        if (self.source is None) != (self.target is None) or (
            self.source is not None and self.kind != DefinitionKind.RELATIONSHIP
        ):
            raise ValueError("Only relationships take an endpoint pair")


@dataclass(frozen=True, slots=True, kw_only=True)
class Link:
    """Allowed direction and optional inverse name for a relationship slot."""

    alternative: AlternativeId
    slot: SlotId
    source: SlotId
    target: SlotId
    inverse: str | None = None

    def __post_init__(self) -> None:
        _ = check(record=self)
        if self.inverse is not None:
            labels(self.inverse)


@dataclass(frozen=True, slots=True, kw_only=True)
class Detail:
    """An atomic rule slot counted as a clause or a constraint."""

    alternative: AlternativeId
    slot: SlotId
    kind: DetailKind

    def __post_init__(self) -> None:
        _ = check(record=self)


@dataclass(frozen=True, slots=True, kw_only=True)
class Prohibition:
    """A specific forbidden assertion, independent of the positive roles it concerns."""

    probe: ProbeId
    fact: Fact

    def __post_init__(self) -> None:
        _ = check(record=self)


@dataclass(frozen=True, slots=True, kw_only=True)
class BoundCheck:
    """Test an observed cardinality restriction with independent record sizes."""

    probe: ProbeId
    name: str
    conforming: int
    near_miss: int

    def __post_init__(self) -> None:
        _ = check(record=self)
        labels(self.name)
        if min(self.conforming, self.near_miss) < 0 or self.near_miss == self.conforming:
            raise ValueError("Invalid bound examples")


@dataclass(frozen=True, slots=True, kw_only=True)
class Conflict:
    """Independent sources in tension and optional justified precedence."""

    id: str
    question: QuestionId
    first: Locator
    second: Locator
    precedence: str | None = None

    def __post_init__(self) -> None:
        _ = check(record=self)
        labels(self.id)
        if self.first == self.second:
            raise ValueError("Supply both conflict authorities")
        if self.precedence is not None:
            labels(self.precedence)


@dataclass(frozen=True, slots=True, kw_only=True)
class Guide(Artifact):
    """Fixed interpretation shared across all arms. The custodian pins its digest."""

    meanings: Sequence[Meaning]
    links: Sequence[Link] = ()
    extras: Sequence[Extra] = ()
    details: Sequence[Detail] = ()
    bounds: Sequence[BoundCheck] = ()
    prohibitions: Sequence[Prohibition] = ()
    conflicts: Sequence[Conflict] = ()
    unanswerable: Sequence[QuestionId] = ()
    out_of_profile: Sequence[str] = ()
    format: Literal["evaluation.guide.v1"] = field(default="evaluation.guide.v1", init=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "meanings",
            unique(items=self.meanings, kind=Meaning, key=lambda m: m.observable.value),
        )
        object.__setattr__(self, "details", tuple(self.details))
        object.__setattr__(
            self,
            "prohibitions",
            unique(items=self.prohibitions, kind=Prohibition, key=lambda p: p.probe.value),
        )
        object.__setattr__(self, "links", tuple(self.links))
        object.__setattr__(
            self, "bounds", unique(items=self.bounds, kind=BoundCheck, key=lambda b: b.probe.value)
        )
        object.__setattr__(
            self, "extras", unique(items=self.extras, kind=Extra, key=lambda e: e.name)
        )
        object.__setattr__(
            self, "conflicts", unique(items=self.conflicts, kind=Conflict, key=lambda c: c.id)
        )
        object.__setattr__(
            self,
            "unanswerable",
            unique(items=self.unanswerable, kind=QuestionId, key=lambda q: q.value),
        )
        object.__setattr__(self, "out_of_profile", texts(items=self.out_of_profile))
        _ = self.serialize()
        facts = [f for m in self.meanings for f in (m.fact, *m.synonyms)] + [
            e.fact for e in self.extras
        ]
        if len(set(facts)) != len(facts):
            raise ValueError("Ambiguous semantic identity")
