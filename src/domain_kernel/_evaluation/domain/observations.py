"""Reader output and measured work. Neither contains a grading decision."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

from domain_kernel._evaluation.domain.alternatives import Delivery, EmissionSlot
from domain_kernel._evaluation.domain.codec import Artifact, check, texts, unique
from domain_kernel._evaluation.domain.identifiers import SlotId
from domain_kernel._evaluation.domain.sources import Locator
from domain_kernel.discovery.domain.identifiers.question_id import QuestionId
from domain_kernel.modeling.domain.enums.definition_kind import DefinitionKind
from domain_kernel.shared.identifiers.content_hash import ContentHash
from domain_kernel.shared.validators.text_validation import TextValidation


class Stage(StrEnum):
    """A separately observed point in a reader's history."""

    PARSED = "parsed"
    DRAFT = "draft"
    ADMITTED = "admitted"
    REPAIRED = "repaired"
    PENDING = "pending"
    REVIEWED = "reviewed"
    REOPENED = "reopened"


class DetailKind(StrEnum):
    """Units measured separately from top-level definitions."""

    CLAUSE = "clause"
    CONSTRAINT = "constraint"


type Kind = DefinitionKind | DetailKind


def labels(*values: str) -> None:
    """Require nonempty identity fields without modifying them."""
    for value in values:
        TextValidation.require_text(value=value, field="Scoring field")


@dataclass(frozen=True, slots=True, kw_only=True)
class Fact:
    """An assertion before or after equivalence normalization."""

    subject: str
    role: str
    value: str
    qualifications: Sequence[str] = ()
    time: str | None = None
    force: str | None = None
    exception: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "qualifications", texts(items=self.qualifications))
        _ = check(record=self)
        labels(self.subject, self.role, self.value)


@dataclass(frozen=True, slots=True, kw_only=True)
class Citation:
    """One submitted occurrence, even if its locator does not resolve."""

    id: str
    location: Locator

    def __post_init__(self) -> None:
        _ = check(record=self)
        labels(self.id)


@dataclass(frozen=True, slots=True, kw_only=True)
class Reference:
    """One claim to citation association with its asserted source role."""

    citation: str
    role: str

    def __post_init__(self) -> None:
        _ = check(record=self)
        labels(self.citation, self.role)


@dataclass(frozen=True, slots=True, kw_only=True)
class Claim:
    """One atomic assertion on a named part of an emission."""

    part: str
    fact: Fact
    citations: Sequence[Reference] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "citations", tuple(self.citations))
        _ = check(record=self)
        labels(self.part)


@dataclass(frozen=True, slots=True, kw_only=True)
class Emission:
    """An occurrence with local endpoint IDs and optional graph-qualified shape."""

    id: str
    name: str
    kind: DefinitionKind | DetailKind
    claims: Sequence[Claim]
    source: str | None = None
    target: str | None = None
    shape: EmissionSlot | None = None
    question: QuestionId | None = None
    minimum: int | None = None
    maximum: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "claims", tuple(self.claims))
        _ = check(record=self)
        labels(self.id, self.name)
        if self.shape and (
            self.shape.kind
            != (DefinitionKind.RULE if isinstance(self.kind, DetailKind) else self.kind)
            or self.shape.id != SlotId(self.name)
        ):
            raise ValueError("Shape must describe the emitted name and kind")
        if any(n is not None and n < 0 for n in (self.minimum, self.maximum)):
            raise ValueError("Negative bound")


@dataclass(frozen=True, slots=True, kw_only=True)
class Alert:
    """A claimed conflict and the citation IDs offered as proof."""

    conflict: str
    citations: Sequence[str]
    precedence: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "citations", texts(items=self.citations))
        _ = check(record=self)
        labels(self.conflict)


@dataclass(frozen=True, slots=True, kw_only=True)
class Answer:
    """An explicit answer or abstention, distinct from silence."""

    question: QuestionId
    delivery: Delivery
    alerts: Sequence[Alert] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "alerts", tuple(self.alerts))
        _ = check(record=self)


@dataclass(frozen=True, slots=True, kw_only=True)
class Usage:
    """Measurements for one attempt, including failures and missing instrumentation."""

    elapsed_ms: int | None = None
    tokens: int | None = None
    cached_tokens: int | None = None
    cost_micros: int | None = None
    currency: str | None = None
    review_ms: int | None = None
    paused_ms: int | None = None
    failure: str | None = None

    def __post_init__(self) -> None:
        _ = check(record=self)
        if any(
            v is not None and v < 0
            for v in (
                self.elapsed_ms,
                self.tokens,
                self.cached_tokens,
                self.cost_micros,
                self.review_ms,
                self.paused_ms,
            )
        ):
            raise ValueError("Negative measurement")
        if (self.cost_micros is None) != (self.currency is None):
            raise ValueError("Supply both amount and currency")
        if self.currency is not None:
            labels(self.currency)
        if self.paused_ms is not None and (
            self.review_ms is None or self.paused_ms > self.review_ms
        ):
            raise ValueError("Invalid pause")
        if self.tokens is not None and (self.cached_tokens or 0) > self.tokens:
            raise ValueError("Excess cached tokens")

    @property
    def active_ms(self) -> int | None:
        """Leave unrecorded active time unknown."""
        return (
            None
            if self.review_ms is None or self.paused_ms is None
            else self.review_ms - self.paused_ms
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class Observation(Artifact):
    """An arm-blind inventory. The custodian retains its digest independently."""

    blind_id: str
    input_digest: ContentHash
    stage: Stage
    delivery: Delivery
    emissions: Sequence[Emission]
    citations: Sequence[Citation] = ()
    answers: Sequence[Answer] = ()
    parsed: Sequence[Locator] | None = None
    issued: Sequence[Locator] | None = None
    selected: Sequence[Locator] | None = None
    unsupported: Sequence[DefinitionKind] = ()
    usage: Usage = Usage()
    format: Literal["evaluation.observation.v1"] = field(
        default="evaluation.observation.v1", init=False
    )

    def __post_init__(self) -> None:
        labels(self.blind_id)
        object.__setattr__(
            self,
            "emissions",
            unique(items=self.emissions, kind=Emission, key=lambda e: e.id, ordered=True),
        )
        object.__setattr__(
            self, "citations", unique(items=self.citations, kind=Citation, key=lambda c: c.id)
        )
        object.__setattr__(
            self, "answers", unique(items=self.answers, kind=Answer, key=lambda a: a.question.value)
        )
        object.__setattr__(
            self,
            "unsupported",
            unique(items=self.unsupported, kind=DefinitionKind, key=lambda k: k.value),
        )
        for name, locations in (
            ("parsed", self.parsed),
            ("issued", self.issued),
            ("selected", self.selected),
        ):
            if locations is not None:
                object.__setattr__(self, name, tuple(locations))
        _ = self.serialize()
        if self.delivery != Delivery.DELIVERED and self.emissions:
            raise ValueError("Undelivered emissions")
        if self.delivery == Delivery.ABSTAINED and any(
            a.delivery == Delivery.DELIVERED for a in self.answers
        ):
            raise ValueError("An abstention cannot contain answers")
        if self.delivery == Delivery.MISSING and (self.answers or self.citations):
            raise ValueError("Missing output cannot contain answers")
