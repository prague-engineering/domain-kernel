"""Identify supported observations without rewriting the assigned evidence."""

from typing import Literal, Self

from benchmarks.diagnostics.parity import repair_questions
from benchmarks.diagnostics.recording import Attempt, Work
from benchmarks.diagnostics.trace import Artifact, Defect, Digest, Row, Stage, Text, Trace


class EditMark(Artifact):
    """Independent readings of the issued draft and proposed delta in one exchange."""

    question: Text
    observable: Text
    stage: Literal[Stage.AUTOMATED, Stage.REPAIR]
    exchange: Digest
    before: tuple[Text, ...]
    proposed: tuple[Text, ...]


class Diagnostic(Artifact):
    """Keep the original trace by digest, including claims excluded from attribution."""

    trace: Digest
    gaps: tuple[Stage, ...]
    losses: tuple[Defect, ...]
    confirmed: bool
    question: Text
    observable: Text
    verified: tuple[Stage, ...] = ()
    conflicts: tuple[Stage, ...] = ()
    omitted: bool = False
    severity: Literal["critical", "major", "minor"]

    def reconcile(
        self, trace: Trace, unsupported: frozenset[Stage], *, confirmed: bool, critical: bool
    ) -> Self:
        """Remove unsupported endpoints before calculating exact or bounded losses."""
        gaps = tuple(stage for stage in Stage if stage in unsupported or stage in self.gaps)
        losses = trace.defects(unverified=gaps) if unsupported else self.losses
        return self.model_copy(
            update={
                "gaps": gaps,
                "verified": tuple(
                    r.stage for r in trace.rows if r.state == "observed" and r.stage not in gaps
                ),
                "losses": losses,
                "confirmed": confirmed,
                "severity": "critical" if confirmed and critical else "major",
            }
        )


def receipts(work: Work) -> dict[Stage, Attempt]:
    """The first raw response remains distinct from any later draft retry."""
    logical = {
        "schema-compact-draft": Stage.RAW,
        "procurement_direct": Stage.RAW,
        "whole-graph": Stage.AUTOMATED,
        "targeted": Stage.REPAIR,
    }
    result: dict[Stage, Attempt] = {}
    for send in work.attempts:
        if send.stage in logical:
            _ = result.setdefault(logical[send.stage], send)
    return result


def _confirmed(trace: Trace, stage: Stage, send: Attempt, edits: tuple[EditMark, ...]) -> bool:
    prior = Stage.NORMALIZED if stage == Stage.AUTOMATED else Stage.AUTOMATED
    values = {r.stage: r.reading.value for r in trace.rows if r.state == "observed" and r.reading}
    marks = tuple(
        m
        for m in edits
        if (m.question, m.observable, m.stage) == (trace.key.question, trace.key.observable, stage)
    )
    if len(marks) != 1:
        return False
    mark = marks[0]
    return (
        mark.exchange == send.exchange()
        and mark.before == values.get(prior)
        and mark.proposed == values.get(stage)
        and (not send.empty_edit() or mark.before == mark.proposed)
    )


def _supported(
    trace: Trace,
    row: Row,
    send: Attempt | None,
    edits: tuple[EditMark, ...],
    *,
    rejected: str | None,
) -> bool:
    """A failure must also have an applicable exchange. A refusal is not an edit."""
    stage = row.stage
    if stage not in (Stage.RAW, Stage.AUTOMATED, Stage.REPAIR):
        return True
    if send is None or send.status in ("retryable denial", "resource limit"):
        return False
    if stage == Stage.REPAIR:
        try:
            if (
                send.stage != "targeted"
                or send.spec.stage != "schema-compact-repair"
                or trace.grounded_gap is not True
                or trace.key.question not in repair_questions(send)
            ):
                return False
        except ValueError:
            return False
    if row.state == "failed":
        return not send.structured() or (stage != Stage.RAW and send.exchange() == rejected)
    return send.structured() and (stage == Stage.RAW or _confirmed(trace, stage, send, edits))


def inspect_trace(
    trace: Trace,
    *,
    sends: dict[Stage, Attempt],
    edits: tuple[EditMark, ...],
    duration_ns: int,
    rejected: str | None = None,
) -> Diagnostic:
    """A missing or disputed exchange leaves a gap, never evidence for a new defect."""
    gaps: list[Stage] = []
    for row in trace.rows:
        reading = row.reading
        if not reading:
            if row.state == "unobserved":
                gaps.append(row.stage)
            continue
        send = sends.get(row.stage)
        if (
            (reading.elapsed_ns is not None and reading.elapsed_ns > duration_ns)
            or (
                send
                and (
                    reading.receipt != send.identity
                    or reading.elapsed_ns not in (None, send.elapsed_ns)
                )
            )
            or not _supported(trace, row, send, edits, rejected=rejected)
        ):
            gaps.append(row.stage)
    return Diagnostic(
        trace=trace.digest(),
        question=trace.key.question,
        observable=trace.key.observable,
        confirmed=False,
        severity="major",
        gaps=tuple(gaps),
        losses=trace.defects(unverified=tuple(gaps)),
    )
