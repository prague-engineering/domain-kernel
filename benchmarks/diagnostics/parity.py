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

    role: Text
    publisher: Text
    effective_from: Text | None
    effective_until: Text | None
    supersedes: Text | None


class _Target(BaseModel):
    question_id: Text
    text: Text


class _Frame(BaseModel):
    purpose: Text
    as_of: Text
    source_context: tuple[dict[str, JsonValue], ...]
    competency_questions: tuple[Question, ...] | None = None
    question_scope: dict[str, str] | None = None
    question_targets: tuple[_Target, ...] | None = None
    grounded_gaps: tuple[dict[str, JsonValue], ...] | None = None
    original_passages: tuple[PositiveInt, ...] | None = None

    def roles(self) -> tuple[Role, ...]:
        """Resolve the SDK owner and the direct publisher to the same role."""
        roles: list[Role] = []
        for source in self.source_context:
            fields = source.get("fields", source)
            if not isinstance(fields, dict):
                raise TypeError("Missing source fields")
            roles.append(
                Role.model_validate(
                    {
                        "role": fields.get("role"),
                        "publisher": fields.get("owner")
                        if "fields" in source
                        else fields.get("publisher"),
                        "effective_from": fields.get("effective_from"),
                        "effective_until": fields.get("effective_until"),
                        "supersedes": fields.get("supersedes"),
                    }
                )
            )
        return tuple(roles)


class _Request(BaseModel):
    context_json: Text
    inputs: list[dict[str, JsonValue]]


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
                if not self._matches_frame(frame, send):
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

    def _matches_frame(self, frame: _Frame, send: Attempt) -> bool:
        scope = {q.id: q.text for q in self.questions}
        if (
            frame.purpose != self.purpose
            or frame.as_of != self.as_of
            or frame.roles() != self.roles
        ):
            return False
        if (
            send.stage not in ("whole-graph", "targeted")
            and frame.competency_questions != self.questions
        ):
            return False
        if frame.competency_questions is not None and frame.competency_questions != self.questions:
            return False
        if send.stage in ("whole-graph", "targeted") and (
            not frame.question_targets
            or tuple((q.question_id, q.text) for q in frame.question_targets)
            != tuple(scope.items())
            or bool(frame.grounded_gaps) != (send.stage == "targeted")
        ):
            return False
        if send.stage == "procurement_direct":
            return frame.question_scope in (None, scope)
        return frame.question_scope == scope
