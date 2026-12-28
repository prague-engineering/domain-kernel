"""Prepare immutable execution inputs through explicitly granted host bindings."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal, Protocol, runtime_checkable

from domain_kernel._evaluation.domain.codec import Artifact, check, unique
from domain_kernel._evaluation.domain.identifiers import CaseId, FamilyId
from domain_kernel._evaluation.domain.sources import (
    CaseQuestion,
    CaseSource,
    ExecutionInput,
    Locator,
    Parser,
    SourcePin,
    locate_lines,
)
from domain_kernel.shared.hashing import Hashing
from domain_kernel.shared.validators.sequence_validation import SequenceValidation
from domain_kernel.shared.validators.text_validation import TextValidation


class Split(StrEnum):
    """Mutually exclusive dataset allocations for one independent family."""

    DEVELOPMENT = "development"
    VALIDATION = "validation"
    REGRESSION = "regression"
    PROTECTED = "protected"


class Track(StrEnum):
    """Separate common claims from additional specialist capabilities."""

    COMMON = "common"
    SPECIALIST = "specialist"


@runtime_checkable
class SourceResolver(Protocol):
    """Host-owned lookup for explicitly granted pins only."""

    async def resolve(self, *, pin: SourcePin) -> bytes:
        """Return the exact bytes for an authorized pin."""
        ...


type SourceBindings = Mapping[SourcePin, bytes | SourceResolver]


def _verify(*, pin: SourcePin, content: bytes) -> None:
    if (
        type(content) is not bytes
        or Hashing.hash_bytes(content=content).value != pin.revision.value
    ):
        raise ValueError("Source revision mismatch")


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class EvaluationCase(Artifact):
    """A stable case declaration whose digest identifies this exact revision."""

    id: CaseId
    family: FamilyId
    ancestry: Sequence[CaseId]
    split: Split
    track: Track
    sources: Sequence[CaseSource]
    parser: Parser
    questions: Sequence[CaseQuestion]
    context: Sequence[str]
    format: Literal["evaluation.case.v1"] = field(default="evaluation.case.v1", init=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "ancestry", unique(items=self.ancestry, kind=CaseId, key=lambda case: case.value)
        )
        object.__setattr__(
            self,
            "sources",
            unique(
                items=self.sources,
                kind=CaseSource,
                key=lambda item: item.pin.source.value,
                ordered=True,
            ),
        )
        object.__setattr__(
            self,
            "questions",
            unique(
                items=self.questions,
                kind=CaseQuestion,
                key=lambda question: question.id.value,
                ordered=True,
            ),
        )
        object.__setattr__(
            self,
            "context",
            SequenceValidation.snapshot_sequence(
                items=self.context, item_type=str, field="Context"
            ),
        )
        for text in self.context:
            TextValidation.require_text(value=text, field="Context")
        if self.id in self.ancestry or not self.sources or not self.questions:
            raise ValueError("Supply sources, questions and distinct parent cases")
        _ = self.serialize()

    async def prepare(self, *, bindings: SourceBindings) -> PreparedCase:
        """Authorize the entire case, then read and verify only those pinned sources."""
        pins = tuple(item.pin for item in self.sources)
        grants = frozenset(bindings)
        if not grants.issuperset(pins):
            raise PermissionError("Unapproved source or revision")
        targets = tuple(bindings[pin] for pin in pins)
        if any(
            type(target) is not bytes and not isinstance(target, SourceResolver)
            for target in targets
        ):
            raise TypeError("Bind only pinned bytes or host resolvers")
        sources: list[str] = []
        for pin, target in zip(pins, targets, strict=True):
            content = target if isinstance(target, bytes) else await target.resolve(pin=pin)
            _verify(pin=pin, content=content)
            sources.append(content.decode("utf-8"))
        request = ExecutionInput(
            sources=sources,
            parser=self.parser,
            questions=tuple(item.text for item in self.questions),
            context=self.context,
        )
        return PreparedCase(case=self, input=request)


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class PreparedCase:
    """A verified association between a private declaration and a detached public input."""

    case: EvaluationCase
    input: ExecutionInput

    def __post_init__(self) -> None:
        _ = check(record=self)
        if (
            self.case.parser != self.input.parser
            or self.case.context != self.input.context
            or tuple(question.text for question in self.case.questions) != self.input.questions
        ):
            raise ValueError("Execution input does not match the case")
        for source, text in zip(self.case.sources, self.input.sources, strict=True):
            _verify(pin=source.pin, content=text.encode("utf-8"))

    def locate(self, *, pin: SourcePin, line: int) -> Locator:
        """Capture an exact half-open character span for an authoring line label."""
        for source, text in zip(self.case.sources, self.input.sources, strict=True):
            if source.pin == pin:
                if type(line) is not int or line < 1:
                    raise ValueError("Use a positive line number")
                (record,) = locate_lines(pin=pin, parser=self.input.parser, text=text, lines={line})
                return record
        raise ValueError("Unknown evidence source or revision")
