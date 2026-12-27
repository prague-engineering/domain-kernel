"""Host-independent source declarations, reader inputs and exact text coordinates."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from domain_kernel._evaluation.domain.codec import Artifact, canonical, check, texts
from domain_kernel.discovery.domain.identifiers.evidence_capture_id import EvidenceCaptureId
from domain_kernel.discovery.domain.identifiers.question_id import QuestionId
from domain_kernel.shared.hashing import Hashing
from domain_kernel.shared.validators.sequence_validation import SequenceValidation
from domain_kernel.shared.validators.text_validation import TextValidation
from domain_kernel.sources.domain.identifiers.source_id import SourceId
from domain_kernel.sources.domain.identifiers.source_revision_id import SourceRevisionId
from domain_kernel.sources.domain.parsed import DocumentSpan


@dataclass(frozen=True, slots=True, kw_only=True)
class SourcePin:
    """Authorize this source identity only at the given full-content hash."""

    source: SourceId
    revision: SourceRevisionId

    def __post_init__(self) -> None:
        _ = check(record=self)


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class CaseSource:
    """Record provenance and rights separately from the host's read permission."""

    pin: SourcePin
    rights: str
    license: str
    permissions: Sequence[str]

    def __post_init__(self) -> None:
        object.__setattr__(self, "permissions", texts(items=self.permissions))
        _ = check(record=self)
        TextValidation.require_text(value=self.rights, field="Rights")
        TextValidation.require_text(value=self.license, field="License")


@dataclass(frozen=True, slots=True, kw_only=True)
class Parser:
    """Split UTF-8 text at an explicit delimiter without newline conversion."""

    separator: Literal["\n", "\r\n"] = "\n"
    format: Literal["utf8-lines-v1"] = field(default="utf8-lines-v1", init=False)

    def __post_init__(self) -> None:
        _ = check(record=self)


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class CaseQuestion:
    """A stable private reference to an ordered competency question."""

    id: QuestionId
    text: str

    def __post_init__(self) -> None:
        _ = check(record=self)
        TextValidation.require_text(value=self.text, field="Question")


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class ExecutionInput(Artifact):
    """The complete reader request, with source and question references by position only."""

    sources: Sequence[str]
    parser: Parser
    questions: Sequence[str]
    context: Sequence[str]
    format: Literal["evaluation.input.v1"] = field(default="evaluation.input.v1", init=False)

    def __post_init__(self) -> None:
        for name, items in (
            ("sources", self.sources),
            ("questions", self.questions),
            ("context", self.context),
        ):
            values = SequenceValidation.snapshot_sequence(items=items, item_type=str, field=name)
            for value in values:
                TextValidation.require_text(value=value, field=name)
            object.__setattr__(self, name, values)
        if not self.sources or not self.questions:
            raise ValueError("Supply sources and ordered questions")
        _ = self.serialize()


@dataclass(frozen=True, slots=True, kw_only=True)
class Locator:
    """A one-based authoring label tied to an independently checkable capture and record."""

    pin: SourcePin
    capture: EvidenceCaptureId
    line: int
    span: DocumentSpan

    def __post_init__(self) -> None:
        _ = check(record=self)
        if self.line < 1:
            raise ValueError("Use a positive line number")


@dataclass(frozen=True, slots=True, kw_only=True)
class _Capture:
    pin: SourcePin
    parser: Parser


def locate_line(*, pin: SourcePin, parser: Parser, text: str, line: int) -> Locator:
    """Resolve a record by position even when multiple records have identical text."""
    if type(line) is not int or line < 1:
        raise ValueError("Use a positive line number")
    start = 0
    for _ in range(line - 1):
        end = text.find(parser.separator, start)
        if end == -1:
            raise ValueError("Missing evidence line")
        start = end + len(parser.separator)
    end = text.find(parser.separator, start)
    span = DocumentSpan(start=start, end=len(text) if end == -1 else end)
    capture = Hashing.hash_bytes(content=canonical(record=_Capture(pin=pin, parser=parser)))
    return Locator(pin=pin, capture=EvidenceCaptureId(value=capture.value), line=line, span=span)
