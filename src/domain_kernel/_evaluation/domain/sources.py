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


def resolve_lines(*, pin: SourcePin, parser: Parser, text: str, lines: set[int]) -> set[Locator]:
    """Scan once through the last requested record, skipping empty or absent spans."""
    digest = Hashing.hash_bytes(content=canonical(record=_Capture(pin=pin, parser=parser)))
    capture = EvidenceCaptureId(value=digest.value)
    resolved: set[Locator] = set()
    start = 0
    for line in range(1, max(lines, default=0) + 1):
        end = text.find(parser.separator, start)
        stop = len(text) if end == -1 else end
        if line in lines and start < stop:
            span = DocumentSpan(start=start, end=stop)
            resolved.add(Locator(pin=pin, capture=capture, line=line, span=span))
        if end == -1:
            break
        start = end + len(parser.separator)
    return resolved


def locate_lines(*, pin: SourcePin, parser: Parser, text: str, lines: set[int]) -> set[Locator]:
    """Require every requested span when authoring or binding private evidence."""
    resolved = resolve_lines(pin=pin, parser=parser, text=text, lines=lines)
    if len(resolved) != len(lines):
        raise ValueError("Missing evidence line")
    return resolved
