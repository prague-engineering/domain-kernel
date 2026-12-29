"""Identify supported observations without rewriting the assigned evidence."""

from typing import Literal

from benchmarks.diagnostics.recording import Attempt, Work
from benchmarks.diagnostics.trace import Artifact, Defect, Digest, Stage, Text, Trace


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


def inspect_trace(
    trace: Trace, *, sends: dict[Stage, Attempt], edits: tuple[EditMark, ...], duration_ns: int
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
                    or (row.state == "observed" and not send.structured())
                )
            )
            or (
                row.stage in (Stage.AUTOMATED, Stage.REPAIR)
                and row.state == "observed"
                and (not send or not _confirmed(trace, row.stage, send, edits))
            )
        ):
            gaps.append(row.stage)
    return Diagnostic(
        trace=trace.digest(), gaps=tuple(gaps), losses=trace.defects(unverified=tuple(gaps))
    )
