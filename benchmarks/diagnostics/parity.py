"""Audit actual SDK envelopes against one independently frozen input per variant."""

import json
from typing import Self

from pydantic import BaseModel, JsonValue, PositiveInt, model_validator

from benchmarks.diagnostics.recording import Attempt, Work, normalize_inputs
from benchmarks.diagnostics.trace import Artifact, Digest, Text, fingerprint


class Passage(Artifact):
    """Two approved representations of one passage with the same stable citations."""

    parsed: Digest
    issued: Digest
    citations: Digest


class Question(Artifact):
    """An ordered, visible question, without the held answer key."""

    id: Text
    text: Text


class Role(Artifact):
    """Common source scope in both SDK and structured direct requests."""

    source: Text | None = None
    revision: Digest | None = None
    role: Text
    publisher: Text
    effective_from: Text | None
    effective_until: Text | None
    supersedes: Text | None


def _fields(value: JsonValue) -> dict[str, JsonValue]:
    if not isinstance(value, dict):
        raise TypeError("Missing source fields")
    fields = value.get("fields", value)
    if not isinstance(fields, dict):
        raise TypeError("Invalid source record")
    return fields


def _revision(value: JsonValue) -> str:
    fields = _fields(value)
    identity = _fields(fields.get("revision_id")).get("value")
    if not isinstance(identity, str) or not identity.startswith("sha256:"):
        raise ValueError("Unidentified source revision")
    return identity.removeprefix("sha256:")


def _date(value: JsonValue) -> JsonValue:
    """Only unwrap the SDK's tagged date, leaving direct ISO dates intact."""
    if isinstance(value, dict) and set(value) == {"date"}:
        return value["date"]
    return value


def _citations(groups: list[dict[str, JsonValue]], revision: str) -> list[int]:
    result: list[int] = []
    for number, group in enumerate(groups, 1):
        evidence = group.get("evidence")
        if not isinstance(evidence, list) or len(evidence) != 1:
            raise ValueError("Require one source per group")
        if _revision(_fields(evidence[0]).get("source")) == revision:
            result.append(number)
    return result


class _Gap(BaseModel):
    question_id: Text
    facet: Text
    status: Text


class _Target(BaseModel):
    facet_id: PositiveInt
    question_id: Text
    text: Text


class _Frame(BaseModel):
    purpose: Text
    as_of: Text
    source_context: tuple[dict[str, JsonValue], ...]
    competency_questions: tuple[Question, ...] | None = None
    question_scope: dict[str, str] | None = None
    question_targets: tuple[_Target, ...] | None = None
    grounded_gaps: tuple[_Gap, ...] | None = None
    original_passages: tuple[PositiveInt, ...] | None = None

    def roles_match(self, roles: tuple[Role, ...], groups: list[dict[str, JsonValue]]) -> bool:
        """Resolve signed source names to exact SDK revision records in packet order."""
        if len(roles) != len(self.source_context):
            return False
        sources = tuple(_fields(entry) for entry in self.source_context)
        revisions = {
            role.source: entry.get("revision") for role, entry in zip(roles, sources, strict=True)
        }
        for role, entry in zip(roles, sources, strict=True):
            compact = "revision" in entry
            if role.revision:
                if compact and _revision(entry["revision"]) != role.revision:
                    return False
                if not compact and _citations(groups, role.revision) != entry.get("citations"):
                    return False
            previous = role.supersedes
            supersedes = revisions.get(previous) if compact and previous is not None else previous
            if previous is not None and supersedes is None:
                return False
            if (
                entry.get("supersedes") != supersedes
                or entry.get("role") != role.role
                or entry.get("owner" if compact else "publisher") != role.publisher
                or _date(entry.get("effective_from")) != role.effective_from
                or _date(entry.get("effective_until")) != role.effective_until
            ):
                return False
        return True

    def review_matches(self, scope: dict[str, str], *, targeted: bool) -> bool:
        """Keep original positions. A targeted edit contains only grounded missing questions."""
        gaps = self.grounded_gaps or ()
        missing = {gap.question_id for gap in gaps}
        if bool(gaps) != targeted or any(
            gap.status != "missing_model" or gap.facet != scope.get(gap.question_id) for gap in gaps
        ):
            return False
        targets = tuple(
            (i, name, text)
            for i, (name, text) in enumerate(scope.items(), 1)
            if not targeted or name in missing
        )
        return (
            self.question_scope == {name: text for _, name, text in targets}
            and tuple((q.facet_id, q.question_id, q.text) for q in self.question_targets or ())
            == targets
        )


class _Request(BaseModel):
    context_json: Text
    inputs: list[dict[str, JsonValue]]


def repair_questions(send: Attempt) -> frozenset[str]:
    """Recover the edited scope from the recorded request without making another send."""
    request = _Request.model_validate_json(send.request_bytes, strict=True)
    frame = _Frame.model_validate_json(request.context_json, strict=True)
    questions = frozenset(g.question_id for g in frame.grounded_gaps or ())
    if not questions or questions != frozenset(frame.question_scope or ()):
        raise ValueError("Targeted pass without its grounded scope")
    return questions


def _pins(request: _Request) -> tuple[tuple[str, str], ...]:
    """Hash group text and its nonvolatile evidence independently."""
    groups = request.inputs
    normalize_inputs(list(groups))
    pins: list[tuple[str, str]] = []
    for group in groups:
        if not group.get("evidence"):
            raise ValueError("Missing citations")
        text = group.pop("text", None)
        if not isinstance(text, str):
            raise TypeError("Missing passage")
        pins.append(
            (
                fingerprint(text.encode()),
                fingerprint(json.dumps(group, sort_keys=True, allow_nan=False).encode()),
            )
        )
    return tuple(pins)


class Material(Artifact):
    """One custodian-approved map. The two method templates cannot redefine it."""

    variant: Text
    purpose: Text
    as_of: Text
    questions: tuple[Question, ...]
    roles: tuple[Role, ...]
    passages: tuple[Passage, ...]

    @model_validator(mode="after")
    def check(self) -> Self:
        """Require one unambiguous scope and ordered retrieval inventory."""
        if (
            not self.roles
            or not self.passages
            or not self.questions
            or len({q.id for q in self.questions}) != len(self.questions)
        ):
            raise ValueError("Incomplete common input")
        sources = {role.source for role in self.roles}
        revisions = {role.revision for role in self.roles}
        if (
            len(sources) != len(self.roles)
            or len(revisions) != len(self.roles)
            or (len(self.roles) > 1 and (None in sources or None in revisions))
            or any(
                r.supersedes is not None
                and (r.supersedes == r.source or r.supersedes not in sources)
                for r in self.roles
            )
        ):
            raise ValueError("Require distinct named sources and revisions")
        return self

    def question_pin(self) -> str:
        """Commit to question text and order, independently of the method."""
        return fingerprint(
            b"".join(question.model_dump_json().encode() for question in self.questions)
        )

    def matches(self, work: Work, *, extraction_only: bool) -> bool:
        """Compare every attempt including orientation, retries and conditional reviews."""
        full = tuple(range(1, len(self.passages) + 1))
        selected = full
        allow_selection = not extraction_only and any(
            a.stage == "schema-compact-orientation" for a in work.attempts
        )
        try:
            for send in work.attempts:
                request = _Request.model_validate_json(send.request_bytes, strict=True)
                frame = _Frame.model_validate_json(request.context_json, strict=True)
                if not self._matches_frame(frame, send, request):
                    return False
                if send.stage == "schema-compact-draft":
                    selected = frame.original_passages or ()
                    if not selected or (not allow_selection and selected != full):
                        return False
                    if len(set(selected)) != len(selected) or not set(selected) <= set(full):
                        return False
                raw = send.stage in ("procurement_direct", "schema-compact-orientation")
                expected = tuple(
                    (p.parsed if raw else p.issued, p.citations)
                    for i in (full if raw else selected)
                    for p in (self.passages[i - 1],)
                )
                actual = _pins(request)
                valid = (
                    self._focused(actual)
                    if send.stage == "targeted" and not extraction_only
                    else actual == expected
                )
                if not valid:
                    return False
        except (ValueError, TypeError):
            return False
        return bool(work.attempts)

    def _focused(self, actual: tuple[tuple[str, str], ...]) -> bool:
        """The SDK can issue a new sorted subset for grounded gaps. Replay checks its choice."""
        inventory = iter((p.issued, p.citations) for p in self.passages)
        return bool(actual) and all(pair in inventory for pair in actual)

    def _matches_frame(self, frame: _Frame, send: Attempt, request: _Request) -> bool:
        scope = {q.id: q.text for q in self.questions}
        if (
            frame.purpose != self.purpose
            or frame.as_of != self.as_of
            or not frame.roles_match(self.roles, request.inputs)
        ):
            return False
        if (
            send.stage not in ("whole-graph", "targeted")
            and frame.competency_questions != self.questions
        ):
            return False
        if frame.competency_questions is not None and frame.competency_questions != self.questions:
            return False
        if send.stage in ("whole-graph", "targeted"):
            return frame.review_matches(scope, targeted=send.stage == "targeted")
        if send.stage == "procurement_direct":
            return frame.question_scope in (None, scope)
        return frame.question_scope == scope
