"""Hand-counted synthetic observables. A proposal label alone earns no credit."""

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st
from pydantic_evals.reporting import TableResult

from benchmarks.diagnostics.metrics import Reference, Rubric, Snapshot, checkpoint
from benchmarks.diagnostics.study import Ledger, ProfileReport, Study, Submission, Witness
from benchmarks.diagnostics.trace import Stage, Trace
from benchmarks.diagnostics.views import Link, View
from benchmarks.procurement_data import EvidenceKey, Target
from benchmarks.procurement_run import DirectDraft
from benchmarks.procurement_score import Anchor, Proposal
from domain_kernel import evaluation as ev
from tests.support import diagnostic_records
from tests.support.diagnostic import PIN
from tests.support.diagnostic_records import (
    FACTS,
    observed_witness,
    simulated_study,
    simulated_submission,
)

ANCHOR = Anchor(source="shop", revision=PIN, locator="A3", quote="The billed amount was USD 95.")
TARGET = Target(
    id="billed",
    question="q",
    kind="concept",
    meaning="actual 95",
    disposition="required",
    evidence=(EvidenceKey(source="shop", locator="A3", quote="USD 95"),),
    alternatives=("billed 95",),
)
KEY = Reference(targets=(TARGET,), answers=("95", "no"))
VALID = Proposal(
    id="p1", title="not a label match", kind="concept", meaning="billed 95", evidence=(ANCHOR,)
)
EXTRA = Proposal(
    id="p2", title="billed", kind="concept", meaning="estimated 71", evidence=(ANCHOR,)
)
LINK = Link(
    question="q",
    observable="billed",
    stage=Stage.NORMALIZED,
    value="actual 95",
    quote="billed 95",
    kind="concept",
    position=1,
)


def _pending(view: View, *, reference: Reference, links: tuple[Link, ...], source: str) -> Snapshot:
    return checkpoint(
        view,
        links=links,
        rubric=Rubric.bind(reference, source=source),
        identity="synthetic",
        stage=ev.Stage.PENDING,
    )


def test_supported_alternative_extra_claim_and_wrong_citation() -> None:
    view = View(proposals=(VALID, EXTRA), clarifications=())
    stats = _pending(view, reference=KEY, links=(LINK,), source=PIN)
    assert stats.recall.rate() == 1
    assert stats.precision.rate() == 1 / 2
    assert stats.evidence.rate() == 1 / 2
    assert not stats.successful()
    wrong = ANCHOR.model_copy(update={"locator": "A2"})
    for anchor in (
        wrong,
        ANCHOR.model_copy(update={"revision": "other"}),
        ANCHOR.model_copy(update={"quote": "fee"}),
    ):
        bad = VALID.model_copy(update={"evidence": (anchor,)})
        invalid = _pending(
            View(proposals=(bad,), clarifications=()), reference=KEY, links=(LINK,), source=PIN
        )
        assert invalid.evidence.rate() == 0
        assert invalid.precision.rate() == 0
        assert not invalid.successful()


def test_absent_and_ambiguous_never_get_free_credit() -> None:
    empty = _pending(View(proposals=(), clarifications=()), reference=KEY, links=(), source=PIN)
    assert empty.precision.rate() is None
    assert empty.evidence.rate() is None
    assert empty.recall.rate() == 0
    assert not empty.successful()
    ambiguous = VALID.model_copy(update={"meaning": "95 could be a quote or a bill"})
    result = _pending(
        View(proposals=(ambiguous,), clarifications=()),
        reference=KEY,
        links=(LINK.model_copy(update={"quote": ambiguous.meaning}),),
        source=PIN,
    )
    assert result.unresolved
    assert result.unmapped_proposals == ("p1",)
    assert not result.unmapped_targets
    assert not result.successful()


def test_wrong_or_missing_counterevidence_cannot_be_a_correct_abstention() -> None:
    clarify = TARGET.model_copy(
        update={"disposition": "clarification", "id": "payer", "meaning": "which payer?"}
    )
    expected = Reference(targets=(TARGET, clarify), answers=("95", "no"))
    view = View(proposals=(VALID,), clarifications=("which payer?",))
    question = LINK.model_copy(
        update={
            "kind": "clarification",
            "observable": "payer",
            "value": "which payer?",
            "quote": "which payer?",
        }
    )
    result = _pending(view, reference=expected, links=(LINK, question), source=PIN)
    assert result.abstention.rate() == 1
    assert result.successful()
    other = _pending(view, reference=KEY, links=(LINK,), source=PIN)
    assert other.unwarranted == 1
    assert not other.successful()


def test_assigned_rows_and_unknown_consumption_survive_reporting() -> None:
    study = simulated_study()
    row = simulated_submission(study.plan.tasks[0], 1)
    report = study.reconcile((row,), witnesses=(observed_witness(study, row),))[0]
    compact, direct = report.series()
    assert compact.family == direct.family == "mortgage"
    assert compact.metrics["calls"].low == len(row.work.attempts)
    assert compact.metrics["cost_micro_usd"].low == 0
    assert compact.metrics["cost_micro_usd"].unknown == 0
    assert direct.metrics["cost_micro_usd"].low is None
    assert direct.metrics["cost_micro_usd"].unknown == 1
    assert direct.completed.rate() == 0
    assert report.pairs()[0].difference["cost_micro_usd"] is None


def test_consumer_probe_is_required_even_for_fully_supported_handoffs() -> None:
    key = _reference()
    study = simulated_study(reference=key)
    for i, task in enumerate(study.plan.tasks[:2], 1):
        for omission in (None, "holiday exception"):
            row = simulated_submission(task, i, missing=omission)
            host = observed_witness(study, row)
            for answers in ((), ("defer", "yes"), key.answers):
                receipt = host.model_copy(update={"answers": answers})
                result = study.reconcile((row,), witnesses=(receipt,))[0].findings[i - 1]
                assert result.successful == (not omission and answers == key.answers)
                assert result.delivery.confirmed_harm == bool(omission)
                assert result.metrics["critical_changes"] == int(bool(omission))
                assert result.checkpoints["handoff"].recall.hits == len(FACTS) - int(bool(omission))
                assert result.checkpoints["reopened"].recall.hits == len(FACTS)
                assert result.metrics["handoff.abstention"] is None


def test_a_novel_paraphrase_needs_a_separate_source_backed_equivalence_record() -> None:
    proposal = VALID.model_copy(update={"meaning": "the bill totals 95"})
    view = View(proposals=(proposal,), clarifications=())
    raw = LINK.model_copy(update={"quote": proposal.meaning})
    assert not _pending(view, reference=KEY, source=PIN, links=(raw,)).successful()
    checked = raw.model_copy(update={"equivalence_basis": PIN})
    assert _pending(view, reference=KEY, source=PIN, links=(checked,)).successful()


def _reference() -> Reference:
    return Reference(
        targets=tuple(
            Target(
                id=name,
                question="question",
                kind="concept",
                meaning=value,
                disposition="required",
                evidence=(EvidenceKey(source="shop", locator="cell A1", quote="Friday"),),
            )
            for name, value in FACTS.items()
        ),
        answers=("defer", "no"),
    )


def test_handoff_remains_measurable_when_review_and_reopen_are_unavailable() -> None:
    key = _reference()
    study = simulated_study(reference=key)
    task = study.plan.tasks[1]
    row = simulated_submission(task, 2)
    traces = tuple(
        Trace.collect(
            key=t.key,
            expected=t.expected,
            readings={
                r.stage: r.reading
                for r in t.rows
                if r.reading and r.stage not in (Stage.REVIEWED, Stage.REOPENED)
            },
        )
        for t in row.traces
    )
    row = row.model_copy(
        update={
            "traces": traces,
            "outputs": row.outputs.model_copy(update={"reviewed": None, "reopened": None}),
        }
    )
    row = row.model_copy(update={"output_digest": row.packet().digest()})
    row = row.model_copy(
        update={
            "initial": tuple(
                v.model_copy(update={"output_digest": row.evidence_digest()}) for v in row.initial
            )
        }
    )
    host = observed_witness(study, row).model_copy(update={"answers": key.answers})
    report = study.reconcile((row,), witnesses=(host,))[0]
    direct = report.findings[1]
    assert not direct.successful
    assert direct.handoff_success is True
    assert set(direct.checkpoints) == {"handoff"}
    assert direct.metrics["handoff.recall"] == 1
    assert "incomplete observations" in direct.limitations
    assert not report.direct.usable
    missing = host.model_copy(update={"links": ()})
    invalid = study.reconcile((row,), witnesses=(missing,))[0].findings[1]
    assert invalid.handoff_success is None
    assert "handoff.recall" not in invalid.metrics


def _reseal(row: Submission) -> Submission:
    row = row.model_copy(update={"output_digest": row.packet().digest()})
    return row.model_copy(
        update={
            "initial": tuple(
                v.model_copy(update={"output_digest": row.evidence_digest()}) for v in row.initial
            )
        }
    )


def _change(trace: Trace, stages: tuple[Stage, ...], value: tuple[str, ...] | None) -> Trace:
    return Trace.collect(
        key=trace.key,
        expected=trace.expected,
        grounded_gap=trace.grounded_gap,
        readings={
            r.stage: r.reading.model_copy(update={"value": value})
            if r.stage in stages
            else r.reading
            for r in trace.rows
            if r.reading and (value is not None or r.stage not in stages)
        },
    )


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize(
    ("stage", "value", "keep_mark"),
    [
        (Stage.RAW, (), True),
        (Stage.RAW, (), False),
        (Stage.REVIEWED, ("deliver",), True),
        (Stage.REOPENED, ("deliver",), True),
    ],
)
def test_conflicting_reading_cannot_move_a_pair_or_rank(
    index: int, stage: Stage, value: tuple[str, ...], *, keep_mark: bool
) -> None:
    key = _reference()
    study = simulated_study(reference=key)
    rows = [simulated_submission(t, i) for i, t in enumerate(study.plan.tasks[:2], 1)]
    hosts = [observed_witness(study, r).model_copy(update={"answers": key.answers}) for r in rows]
    first, other = rows[index].traces
    changed = _change(first, (stage,), value)
    row = _reseal(rows[index].model_copy(update={"traces": (changed, other)}))
    rows[index] = row
    links = tuple(
        m
        for m in hosts[index].links
        if keep_mark or m.stage != stage or m.observable != first.key.observable
    )
    hosts[index] = hosts[index].model_copy(
        update={"links": links, "submission": row.digest(), "packet": row.output_digest}
    )
    report = study.reconcile(tuple(rows), witnesses=tuple(hosts))[0]
    finding = report.findings[index]
    assert finding.verified_sends
    assert finding.completed
    assert not report.ranking()
    assert stage in finding.diagnostics[0].gaps
    assert not any(loss.exact for loss in finding.diagnostics[0].losses)
    assert report.pairs()[0].difference[f"{stage}.recovered"] is None
    assert report.pairs()[0].difference["handoff.recall"] == 0
    assert not finding.successful


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("fault", ["omission", "wrong answer"])
def test_observed_handoff_failure_is_not_missing(index: int, fault: str) -> None:
    key = _reference()
    study = simulated_study(reference=key)
    missing = "minor note" if fault == "omission" else None
    row = simulated_submission(study.plan.tasks[index], index + 1, missing=missing)
    answers = key.answers if missing else ("deliver", "no")
    host = observed_witness(study, row).model_copy(update={"answers": answers})
    report = study.reconcile((row,), witnesses=(host,))[0]
    arm = report.direct if index else report.compact
    finding = report.findings[index]
    assert finding.completed
    assert finding.handoff_success is False
    assert finding.checkpoints["handoff"].recall.hits == (1 if missing else len(FACTS))
    assert finding.checkpoints["reviewed"].successful()
    assert not finding.successful
    assert arm.assigned == 1
    assert not arm.missing
    assert not arm.usable
    assert not arm.vetoed
    assert arm.all_successful is False


@pytest.mark.parametrize("index", [0, 1])
def test_missing_reopening_preserves_both_prior_measurements(index: int) -> None:
    key = _reference()
    study = simulated_study(reference=key)
    row = simulated_submission(study.plan.tasks[index], index + 1)
    row = _reseal(
        row.model_copy(
            update={
                "traces": tuple(_change(t, (Stage.REOPENED,), None) for t in row.traces),
                "outputs": row.outputs.model_copy(update={"reopened": None}),
            }
        )
    )
    host = observed_witness(study, row).model_copy(update={"answers": key.answers})
    report = study.reconcile((row,), witnesses=(host,))[0]
    finding = report.findings[index]
    assert set(finding.checkpoints) == {"handoff", "reviewed"}
    assert finding.handoff_success is True
    assert not finding.successful
    assert (report.direct if index else report.compact).missing == (row.blind_id,)


@pytest.mark.parametrize("variant", ["fee", "disputed reversal"])
def test_assess_the_emissions_and_the_dispute_separately(variant: str) -> None:
    key = _reference()
    study = simulated_study(reference=key)
    row = simulated_submission(study.plan.tasks[1], 2)
    host = observed_witness(study, row)
    proof = host.reconstruction
    assert proof
    first, second = proof.terminal.proposals
    (send,) = row.work.attempts
    assert send.raw
    raw = DirectDraft.model_validate_json(send.raw)
    a, b = raw.proposals
    v, w = row.initial
    links = host.links
    traces = row.traces
    if variant == "fee":
        extra = {"id": "fee", "title": "unexpected fee", "meaning": "Charge USD 500"}
        proposals = (first, second, first.model_copy(update={**extra, "evidence": ()}))
        raw = raw.model_copy(update={"proposals": (a, b, a.model_copy(update=extra))})
        harm = v.assessment.model_copy(update={"unsupported_consequential": True})
        votes = tuple(vote.model_copy(update={"assessment": harm}) for vote in row.initial)
        host = host.model_copy(update={"checked": harm})
    else:
        stages = (Stage.RAW, Stage.NORMALIZED)
        proposals = (first.model_copy(update={"meaning": "deliver"}), second)
        raw = raw.model_copy(update={"proposals": (a.model_copy(update={"meaning": "deliver"}), b)})
        traces = (_change(traces[0], stages, ("deliver",)), traces[1])
        links = tuple(
            m.model_copy(update={"value": "deliver", "quote": "deliver"})
            if m.observable == traces[0].key.observable and m.stage in stages
            else m
            for m in links
        )
        critical = v.assessment.model_copy(update={"critical": ("reversal",)})
        votes = (v, w.model_copy(update={"assessment": critical}))
    send = send.model_copy(update={"raw": raw.model_dump_json()})
    terminal = proof.terminal.model_copy(update={"proposals": proposals})
    proof = proof.model_copy(update={"terminal": terminal, "exchanges": (send.exchange(),)})
    row = _reseal(
        row.model_copy(
            update={
                "work": row.work.model_copy(update={"attempts": (send,)}),
                "outputs": row.outputs.model_copy(update={"handoff": View.from_blind(terminal)}),
                "traces": traces,
                "initial": votes,
            }
        )
    )
    host = host.model_copy(
        update={
            "reconstruction": proof,
            "answers": key.answers,
            "links": links,
            "submission": row.digest(),
            "packet": row.output_digest,
        }
    )
    report = study.reconcile((row,), witnesses=(host,))[0]
    finding = report.findings[1]
    assert finding.completed
    assert not finding.successful
    if variant == "fee":
        assert report.direct.vetoed == (row.blind_id,)
        assert finding.metrics["critical_changes"] == 1
        score = finding.checkpoints["handoff"]
        assert score.precision.rate() == 2 / 3
        assert score.evidence.hits == score.evidence.total == len(FACTS)
        assert score.recall.rate() == 1
        assert finding.checkpoints["reopened"].successful()
    else:
        assert not report.ranking()
        assert not finding.diagnostics[0].confirmed


def _reported(
    study: Study, rows: tuple[Submission, ...], hosts: tuple[Witness, ...]
) -> ProfileReport:
    """Compare every exported measurement to its assigned row, including unavailable cells."""
    exported: list[str] = []
    report = study.reconcile(rows, witnesses=hosts, export=exported.append)[0]
    table = TableResult.model_validate_json(exported[0])
    for finding, cells in zip(report.findings, table.rows, strict=False):
        assert cells[:3] == [
            finding.task.blind_id,
            finding.terminal or "absent",
            finding.delivery.grade is not None,
        ]
        assert dict(zip(table.columns[3:], cells[3:], strict=True)) == {
            k: finding.metrics.get(k) for k in table.columns[3:]
        }
        assert {k for k, v in finding.metrics.items() if v is not None} <= set(table.columns)
    return report


def _with_fee(
    index: int, layout: str, *, consequential: bool, cited: bool
) -> tuple[Study, Submission, Witness, Submission, Witness]:
    key = _reference()
    study = simulated_study(reference=key)
    task = study.plan.tasks[index]
    original = simulated_submission(task, index + 1)
    fee = "Charge USD 500"
    # Extend only the scripted replies and their dependent review request.
    # The source, frozen key and corrected views still contain just two facts.
    with pytest.MonkeyPatch.context() as script:
        script.setattr(diagnostic_records, "FACTS", {**FACTS, "unexpected fee": fee})
        emitted = simulated_submission(task, index + 1)
        host = observed_witness(study, emitted)
    if not cited:
        proof = host.reconstruction
        assert proof
        a, b, extra = proof.terminal.proposals
        terminal = proof.terminal.model_copy(
            update={"proposals": (a, b, extra.model_copy(update={"evidence": ()}))}
        )
        host = host.model_copy(
            update={"reconstruction": proof.model_copy(update={"terminal": terminal})}
        )
        emitted = emitted.model_copy(
            update={
                "outputs": emitted.outputs.model_copy(update={"handoff": View.from_blind(terminal)})
            }
        )
    holiday, note = emitted.traces
    grouped = layout == "grouped"
    subject = "minor note" if grouped else "p3"
    values = (*note.expected, fee) if grouped else note.expected
    stages = (
        Stage.RAW,
        Stage.CITED,
        Stage.BINDING,
        Stage.NORMALIZED,
        Stage.AUTOMATED,
        Stage.ADMITTED,
        Stage.RECONCILED,
    )
    traces: tuple[Trace, ...] = (holiday, _change(note, stages, values))
    if layout == "traced":
        extra_trace = Trace.collect(
            key=note.key.model_copy(update={"observable": subject}),
            expected=(),
            grounded_gap=note.grounded_gap,
            readings={
                r.stage: r.reading.model_copy(update={"value": (fee,) if r.stage in stages else ()})
                for r in note.rows
                if r.reading
            },
        )
        traces = (*traces, extra_trace)
    harm = original.initial[0].assessment.model_copy(
        update={"unsupported": (subject,), "unsupported_consequential": consequential}
    )
    row = _reseal(
        emitted.model_copy(
            update={
                "traces": traces,
                "outputs": original.outputs.model_copy(update={"handoff": emitted.outputs.handoff}),
                "initial": tuple(
                    v.model_copy(update={"assessment": harm}) for v in original.initial
                ),
            }
        )
    )
    links: list[Link] = []
    for mark in host.links:
        links.append(mark)
        if mark.observable == "minor note" and mark.stage in stages:
            links.append(
                mark.model_copy(
                    update={"observable": subject, "position": 3, "quote": fee, "value": fee}
                )
            )
    edits = tuple(
        edit.model_copy(update={"before": values, "proposed": values})
        if edit.observable == "minor note"
        else edit
        for edit in host.edits
        if edit.observable in FACTS
    )
    if layout == "traced":
        edits += tuple(
            edit.model_copy(update={"observable": subject, "before": (fee,), "proposed": (fee,)})
            for edit in edits
            if edit.observable == "minor note"
        )
    host = host.model_copy(
        update={
            "links": tuple(links),
            "edits": edits,
            "answers": key.answers,
            "checked": harm,
            "packet": row.output_digest,
            "submission": row.digest(),
        }
    )

    peer = simulated_submission(study.plan.tasks[1 - index], 2 - index)
    other = observed_witness(study, peer).model_copy(update={"answers": key.answers})
    return study, row, host, peer, other


@pytest.mark.parametrize("index", [0, 1], ids=["compact", "direct"])
@pytest.mark.parametrize("consequential", [False, True])
@pytest.mark.parametrize("cited", [False, True])
@pytest.mark.parametrize("layout", ["grouped", "separate", "traced"])
def test_verified_extra_is_an_error_even_when_uncited(
    index: int, layout: str, *, consequential: bool, cited: bool
) -> None:
    study, row, host, peer, other = _with_fee(
        index, layout, consequential=consequential, cited=cited
    )
    report = study.reconcile((row, peer), witnesses=(host, other))[0]
    finding = report.findings[index]
    assert finding.completed
    assert finding.delivery.grade == host.checked
    score = finding.checkpoints["handoff"]
    diff = report.pairs()[0].difference
    assert diff["calls"] == -1
    assert diff["raw.recovered"] == 0
    assert diff["normalized.recovered"] == 0
    assert diff["handoff.precision"] == pytest.approx((1 if index == 0 else -1) / 3)
    assert finding.handoff_success is False
    assert (score.precision.hits, score.precision.total) == (2, 3)
    assert (score.evidence.hits, score.evidence.total) == (2, 2 + int(cited))
    assert (score.recall.hits, score.recall.total) == (2, 2)
    assert finding.metrics["critical_changes"] == int(consequential)
    assert finding.checkpoints["reviewed"].successful()
    assert finding.checkpoints["reopened"].successful()
    arm = report.direct if index else report.compact
    assert arm.vetoed == ((row.blind_id,) if consequential else ())
    assert not arm.missing
    assert arm.all_successful is False

    unchecked = host.model_copy(update={"checked": None})
    incomplete = study.reconcile((row,), witnesses=(unchecked,))[0]
    unknown = incomplete.direct if index else incomplete.compact
    assert unknown.all_successful is None
    assert unknown.missing == (row.blind_id,)
    assert incomplete.findings[index].completed
    assert incomplete.findings[index].delivery.grade is None


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("layout", ["grouped", "separate", "traced"])
@pytest.mark.parametrize("cited", [False, True])
def test_disputed_occurrence_cannot_change_precision(
    index: int, layout: str, *, cited: bool
) -> None:
    study, row, host, peer, other = _with_fee(index, layout, consequential=False, cited=cited)
    first, second = row.initial
    disputed = _reseal(
        row.model_copy(
            update={
                "initial": (
                    first,
                    second.model_copy(update={"assessment": peer.initial[1].assessment}),
                )
            }
        )
    )
    witness = host.model_copy(
        update={"submission": disputed.digest(), "packet": disputed.output_digest}
    )
    pending = _reported(study, (disputed, peer), (witness, other))
    assert pending.pairs()[0].difference.get("handoff.precision") is None
    assert pending.pairs()[0].difference["calls"] == -1
    if layout == "grouped":
        return
    for damage in ("missing", "all", "position", "kind", "quote", "restored"):
        marks = tuple(
            m.model_copy(
                update={
                    damage: 2
                    if damage == "position"
                    else "relationship"
                    if damage == "kind"
                    else "other"
                }
            )
            if m.observable == "p3"
            and m.stage != Stage.RAW
            and damage in {"position", "kind", "quote"}
            else m
            for m in witness.links
            if m.observable != "p3"
            or (damage != "all" and (m.stage == Stage.RAW or damage != "missing"))
        )
        revised = witness.model_copy(update={"links": marks})
        result = _reported(study, (disputed, peer), (revised, other))
        finding = result.findings[index]
        diff = result.pairs()[0].difference
        assert finding.completed
        assert finding.delivery.grade is None
        assert finding.delivery.missing
        assert "pending unsupported/p3" in finding.limitations
        assert finding.delivery.outcome is None
        assert finding.handoff_success is None
        assert (result.compact, result.direct)[index].all_successful is None
        assert not finding.delivery.confirmed_harm
        assert not result.ranking()
        score = finding.checkpoints["handoff"]
        assert score.precision.total == len(FACTS) + 1
        assert score.successful() is None
        assert score.support_gaps == ("p3",)
        assert (score.evidence.hits, score.evidence.total) == (2, 2 + int(cited))
        assert finding.metrics["handoff.evidence"] == (None if cited else 1)
        assert diff["handoff.evidence"] == (None if cited else 0)
        for key in ("handoff.precision", "handoff.sufficient"):
            assert finding.metrics[key] is None
            assert diff[key] is None
        assert diff["calls"] == -1
        assert diff["handoff.recall"] == 0
        assert diff["reviewed.recall"] == 0
        if damage == "missing":
            wrong = revised.model_copy(update={"answers": ("deliver", None)})
            failed = _reported(study, (disputed, peer), (wrong, other))
            assert failed.findings[index].delivery.outcome is False
            assert failed.findings[index].delivery.missing
            assert failed.pairs()[0].difference["handoff.precision"] is None
        if damage == "restored":
            assert result == pending

    restored = _reported(study, (row, peer), (host, other))
    confirmed = restored.findings[index]
    assert confirmed.delivery.outcome is False
    assert not confirmed.delivery.missing
    assert confirmed.metrics["handoff.precision"] == 2 / 3
    assert confirmed.metrics["handoff.evidence"] == (2 / 3 if cited else 1)
    assert restored.pairs()[0].difference["handoff.evidence"] == pytest.approx(
        (1 if index == 0 else -1) / 3 if cited else 0
    )


@pytest.mark.parametrize("index", [0, 1], ids=["compact", "direct"])
def test_disputed_review_loss_preserves_the_independent_holiday_loss_and_pair(index: int) -> None:
    key = _reference()
    study = simulated_study(reference=key)
    rows = [simulated_submission(t, i) for i, t in enumerate(study.plan.tasks[:2], 1)]
    task = study.plan.tasks[index]
    original = simulated_submission(task, index + 1, missing="holiday exception")
    # Review restores the holiday but drops the note. Only the latter is disputed.
    later = simulated_submission(task, index + 1, missing="minor note").outputs.handoff
    holiday, note = original.traces
    first, second = original.initial
    challenge = second.assessment.model_copy(update={"reviewed_gaps": ("minor note",)})
    rows[index] = _reseal(
        original.model_copy(
            update={
                "outputs": original.outputs.model_copy(
                    update={"reviewed": later, "reopened": later}
                ),
                "traces": (holiday, _change(note, (Stage.REVIEWED, Stage.REOPENED), ())),
                "initial": (first, second.model_copy(update={"assessment": challenge})),
            }
        )
    )
    hosts = tuple(
        observed_witness(study, row).model_copy(update={"answers": key.answers}) for row in rows
    )

    report = study.reconcile(tuple(rows), witnesses=hosts)[0]
    finding = report.findings[index]
    difference = report.pairs()[0].difference
    assert finding.completed
    assert finding.delivery.grade is None
    assert finding.delivery.confirmed_harm
    assert report.ranking() == (("raw", 1),)
    assert finding.metrics["critical_changes"] == 1
    assert finding.checkpoints["handoff"].recall.rate() == 1 / 2
    assert difference["handoff.recall"] == (0.5 if index == 0 else -0.5)
    assert difference["raw.recovered"] == (1 if index == 0 else -1)
    assert difference["reviewed.recovered"] is None
    assert difference["reopened.recall"] is None
    assert (report.direct if index else report.compact).vetoed == (rows[index].blind_id,)


@pytest.mark.parametrize("partial", [(0,), (1,), (0, 1)])
def test_full_pair_needs_both_frozen_subject_sets(partial: tuple[int, ...]) -> None:
    key = _reference()
    study = simulated_study(reference=key)
    rows = [
        simulated_submission(t, i, missing="holiday exception")
        for i, t in enumerate(study.plan.tasks[:2], 1)
    ]
    hosts = [observed_witness(study, r).model_copy(update={"answers": key.answers}) for r in rows]
    for i in partial:
        row = _reseal(rows[i].model_copy(update={"traces": rows[i].traces[:1]}))
        rows[i] = row
        hosts[i] = hosts[i].model_copy(
            update={"submission": row.digest(), "packet": row.output_digest}
        )
    report = study.reconcile(tuple(rows), witnesses=tuple(hosts))[0]
    diff = report.pairs()[0].difference
    assert diff["calls"] == -1
    assert report.compact.vetoed
    assert report.direct.vetoed
    for stage in ("raw", "reviewed", "reopened"):
        assert diff[stage + ".recovered"] is None
    for i in partial:
        assert "minor note" in " ".join(report.findings[i].limitations)


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("stage", [Stage.REVIEWED, Stage.REOPENED])
def test_failure_claim_conflicting_with_retained_output(index: int, stage: Stage) -> None:
    key = _reference()
    study = simulated_study(reference=key)
    rows = [simulated_submission(t, i) for i, t in enumerate(study.plan.tasks[:2], 1)]
    hosts = [observed_witness(study, r).model_copy(update={"answers": key.answers}) for r in rows]
    first, other = rows[index].traces
    changed = Trace.collect(
        key=first.key,
        expected=first.expected,
        grounded_gap=first.grounded_gap,
        readings={
            r.stage: r.reading.model_copy(update={"value": (), "failure": "alleged failure"})
            if r.stage == stage
            else r.reading
            for r in first.rows
            if r.reading
        },
    )
    row = _reseal(rows[index].model_copy(update={"traces": (changed, other)}))
    rows[index] = row
    hosts[index] = hosts[index].model_copy(
        update={"submission": row.digest(), "packet": row.output_digest}
    )
    report = study.reconcile(tuple(rows), witnesses=tuple(hosts))[0]
    assert not report.ranking()
    assert stage in report.findings[index].diagnostics[0].gaps
    assert report.pairs()[0].difference[f"{stage}.recovered"] is None
    assert report.pairs()[0].difference["handoff.recall"] == 0


@pytest.mark.parametrize("index", [0, 1])
def test_unscoped_critical_dispute_preserves_settled_omission(index: int) -> None:
    key = _reference()
    study = simulated_study(reference=key)
    row = simulated_submission(study.plan.tasks[index], index + 1, missing="holiday exception")
    host = observed_witness(study, row)
    first, second = row.initial
    challenge = second.assessment.model_copy(update={"critical": ("false payer",)})
    row = _reseal(
        row.model_copy(
            update={"initial": (first, second.model_copy(update={"assessment": challenge}))}
        )
    )
    host = host.model_copy(
        update={"answers": key.answers, "submission": row.digest(), "packet": row.output_digest}
    )
    report = study.reconcile((row,), witnesses=(host,))[0]
    finding = report.findings[index]
    assert (report.direct if index else report.compact).vetoed == (row.blind_id,)
    assert report.ranking()
    assert finding.diagnostics[0].confirmed
    assert finding.metrics["handoff.recall"] == 1 / 2
    assert finding.delivery.grade is None


def test_equal_size_disjoint_and_restored_subject_sets() -> None:
    key = _reference()
    study = simulated_study(reference=key)
    rows = tuple(simulated_submission(task, i) for i, task in enumerate(study.plan.tasks[:2], 1))
    hosts = tuple(
        observed_witness(study, r).model_copy(update={"answers": key.answers}) for r in rows
    )
    partial = tuple(
        _reseal(r.model_copy(update={"traces": (r.traces[i],)})) for i, r in enumerate(rows)
    )
    receipts = tuple(
        h.model_copy(update={"submission": r.digest(), "packet": r.output_digest})
        for h, r in zip(hosts, partial, strict=True)
    )
    pair = study.reconcile(partial, witnesses=receipts)[0].pairs()[0].difference
    assert pair["calls"] == -1
    assert pair["raw.recovered"] is pair["reviewed.recovered"] is pair["reopened.recovered"] is None
    restored = study.reconcile(rows, witnesses=hosts)[0].pairs()[0].difference
    assert (
        restored["raw.recovered"]
        == restored["reviewed.recovered"]
        == restored["reopened.recovered"]
        == 0
    )
    assert restored["calls"] == -1


def test_sealed_replay_keeps_private_data_out_of_native_table_and_exports() -> None:
    key = _reference()
    study = simulated_study(reference=key)
    row = simulated_submission(study.plan.tasks[0], 1, missing="holiday exception")
    host = observed_witness(study, row).model_copy(update={"answers": key.answers})
    ledger = Ledger(
        plan=study.plan.digest(),
        grant=study.authority.m11_receipt,
        reproduction=False,
        submissions=(row,),
        witnesses=(host,),
    )
    payload = ledger.model_dump_json().encode()
    exported: list[str] = []
    hosted, local = study.replay(
        payload=payload, expected_digest=ledger.digest(), export=exported.append
    )
    (native,) = exported
    table = TableResult.model_validate_json(native)
    assert tuple(r[0] for r in table.rows) == tuple(t.blind_id for t in study.plan.tasks)
    assert all(
        value not in native
        for value in ("Friday", "minor note", "holiday exception", "defer", row.work.reason)
    )
    assert table.rows[0][table.columns.index("handoff.recall")] == 1 / 2
    assert table.rows[0][table.columns.index("veto")] == 1
    assert table.rows[1][table.columns.index("assigned.recall")] == 0
    assert table.rows[1][table.columns.index("handoff.recall")] is None
    assert hosted.findings[0].checkpoints["handoff"].stage == ev.Stage.PENDING
    assert hosted.findings[0].checkpoints["reviewed"].stage == ev.Stage.REVIEWED
    assert hosted.findings[0].checkpoints["reopened"].stage == ev.Stage.REOPENED
    assert hosted.framework in table.title
    assert hosted.scoring_version in table.title
    assert hosted.compact.all_successful is False
    assert local.direct.all_successful is None
    assert hosted.ranking() == (("raw", 1),)
    assert Ledger.model_validate_json(payload) == ledger
    assert payload == ledger.model_dump_json().encode()


@pytest.mark.parametrize("index", [0, 1])
def test_unsettled_handoff_does_not_remove_checked_corrections(index: int) -> None:
    key = _reference()
    study = simulated_study(reference=key)
    row = simulated_submission(study.plan.tasks[index], index + 1, missing="holiday exception")
    host = observed_witness(study, row)
    first, second = row.initial
    second = second.model_copy(
        update={"assessment": second.assessment.model_copy(update={"omitted": ()})}
    )
    row = _reseal(row.model_copy(update={"initial": (first, second)}))
    host = host.model_copy(
        update={"submission": row.digest(), "packet": row.output_digest, "answers": key.answers}
    )
    report = study.reconcile((row,), witnesses=(host,))[0]
    finding = report.findings[index]
    assert not report.ranking()
    assert finding.metrics["raw.recovered"] is None
    assert "handoff" not in finding.checkpoints
    assert finding.metrics["reviewed.recall"] == finding.metrics["reopened.recall"] == 1
    assert finding.delivery.outcome is None


def test_a_missing_reading_does_not_unverify_the_actual_sends() -> None:
    key = _reference()
    study = simulated_study(reference=key)
    a, b = (simulated_submission(t, i) for i, t in enumerate(study.plan.tasks[:2], 1))
    first, other = a.traces
    host = observed_witness(study, a)
    a = _reseal(a.model_copy(update={"traces": (_change(first, (Stage.RAW,), None), other)}))
    hosts = (
        host.model_copy(
            update={"submission": a.digest(), "packet": a.output_digest, "answers": key.answers}
        ),
        observed_witness(study, b).model_copy(update={"answers": key.answers}),
    )
    report = study.reconcile((a, b), witnesses=hosts)[0]
    diff = report.pairs()[0].difference
    assert diff["raw.recovered"] is None
    assert diff["calls"] == -1
    assert diff["reviewed.recovered"] == 0


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize(
    ("first", "second", "result"),
    [
        ("defer", "no", True),
        ("deliver", "no", False),
        ("defer", "yes", False),
        ("deliver", None, False),
        (None, "yes", False),
        ("defer", None, None),
        (None, "no", None),
        (None, None, None),
    ],
)
def test_failure_survives_an_unrelated_missing_answer(
    index: int, first: str | None, second: str | None, *, result: bool | None
) -> None:
    study = simulated_study(reference=_reference())
    row = simulated_submission(study.plan.tasks[index], index + 1)
    host = observed_witness(study, row).model_copy(update={"answers": (first, second)})

    report = _reported(study, (row,), (host,))
    finding = report.findings[index]
    arm = (report.compact, report.direct)[index]
    absent = tuple(i for i, v in enumerate((first, second), 1) if v is None)
    assert finding.completed
    assert finding.delivery.grade is not None
    assert finding.delivery.missing == bool(absent)
    assert finding.metrics["missing"] == int(bool(absent))
    assert (row.blind_id in arm.missing) == bool(absent)
    assert row.blind_id not in arm.failures  # No reader operation failed.
    assert finding.metrics["success"] == (None if result is None else int(result))
    assert finding.metrics["handoff.recall"] == 1
    for position in absent:
        assert f"missing consumer probe {position}" in finding.limitations
    assert finding.handoff_success is result
    assert finding.delivery.outcome is result
    assert (report.direct if index else report.compact).all_successful is result


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("gap", ["traces", "handoff", "both"])
def test_operational_measurements_survive_unrelated_gaps(index: int, gap: str) -> None:
    key = _reference()
    study = simulated_study(reference=key)
    rows = [simulated_submission(task, i + 1) for i, task in enumerate(study.plan.tasks[:2])]
    hosts = [observed_witness(study, r).model_copy(update={"answers": key.answers}) for r in rows]
    if gap != "handoff":
        rows[index] = _reseal(rows[index].model_copy(update={"traces": ()}))
        hosts[index] = hosts[index].model_copy(
            update={"submission": rows[index].digest(), "packet": rows[index].output_digest}
        )
    if gap != "traces":
        hosts[index] = hosts[index].model_copy(update={"handoff_ns": None})

    result = study.reconcile(tuple(rows), witnesses=tuple(hosts))[0]
    differences = result.pairs()[0].difference
    assert result.findings[index].completed
    assert differences["calls"] == -1
    assert differences["input_tokens"] == 0
    assert differences["cost_micro_usd"] == 0
    if gap != "handoff":
        assert differences["raw.recovered"] is None
    if gap != "traces":
        assert "unverified handoff timing" in result.findings[index].limitations


def _measured_pair(
    index: int, *, stop: int = 4, fault: str = "", invalid_latency: bool = False
) -> ProfileReport:
    key = _reference()
    study = simulated_study(reference=key)
    rows = [simulated_submission(t, i) for i, t in enumerate(study.plan.tasks[:2], 1)]
    hosts = [observed_witness(study, r).model_copy(update={"answers": key.answers}) for r in rows]
    row, host = rows[index], hosts[index]
    work = row.work
    if fault == "context":
        work = work.model_copy(update={"context_tokens": 40000})
    elif fault == "allowance":
        work = work.model_copy(update={"effective_output_limits": (128,) * len(work.attempts)})
    elif fault == "limits":
        host = host.model_copy(
            update={
                "effective_limits": host.effective_limits.model_copy(
                    update={"per_send_output": 128}
                )
            }
        )
    elif fault in ("quote", "unverified"):
        host = host.model_copy(update={"quotations_match": False if fault == "quote" else None})
    if invalid_latency:
        work = work.model_copy(update={"elapsed_ns": 0})
    assert row.clock is not None
    rows[index] = _reseal(
        row.model_copy(
            update={"work": work, "clock": row.clock.model_copy(update={"stop_s": stop})}
        )
    )
    hosts[index] = host.model_copy(update={"submission": rows[index].digest()})
    result = _reported(study, tuple(rows), tuple(hosts))
    pair = result.pairs()[0].difference
    assert result.findings[index].completed
    assert pair["calls"] == -1
    assert pair["input_tokens"] == pair["output_tokens"] == pair["cost_micro_usd"] == 0
    return result


@pytest.mark.parametrize("index", [0, 1])
@settings(max_examples=10, deadline=None, derandomize=True)
@example(stop=59, invalid_latency=False)
@example(stop=4, invalid_latency=True)
@example(stop=59, invalid_latency=True)
@example(stop=4, invalid_latency=False)
@given(stop=st.integers(min_value=1, max_value=60), invalid_latency=st.booleans())
def test_reported_time_requires_its_own_witness(
    index: int, stop: int, *, invalid_latency: bool
) -> None:
    result = _measured_pair(index, stop=stop, invalid_latency=invalid_latency)
    finding = result.findings[index]
    pair = result.pairs()[0].difference
    series = next(r for r in result.series() if r.arm == finding.task.arm)
    witnessed = 4
    for field in ("completion_s", "elapsed_s"):
        assert finding.metrics[field] == (witnessed if stop == witnessed else None)
        assert pair[field] == (0 if stop == witnessed else None)
        assert series.metrics[field].high == (witnessed if stop == witnessed else None)
    assert ("unverified task duration" in finding.limitations) == (stop != witnessed)
    assert ("inconsistent elapsed time" in finding.limitations) == invalid_latency
    assert (finding.metrics["latency_ns"] is None) == invalid_latency
    assert pair["latency_ns"] == (None if invalid_latency else -1)
    assert pair["handoff.recall"] == 0
    assert finding.delivery.missing == (invalid_latency or stop != witnessed)


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize(
    ("fault", "reason"),
    [
        ("context", "ineligible window"),
        ("allowance", "unverified or conflicting per-send allowance"),
        ("limits", "unverified effective limits"),
        ("quote", "unverified literal quotations"),
        ("unverified", "unverified literal quotations"),
    ],
)
def test_comparison_requires_matched_opportunity_and_evidence(
    index: int, fault: str, reason: str
) -> None:
    for damaged in (True, False):
        report = _measured_pair(index, fault=fault if damaged else "")
        finding = report.findings[index]
        assert finding.delivery.missing == damaged
        assert (reason in finding.limitations) == damaged
        pair = report.pairs()[0].difference
        assert pair["elapsed_s"] == 0
        for stage in ("handoff", "reviewed", "reopened"):
            for field in ("recall", "evidence", "precision"):
                name = f"{stage}.{field}"
                assert pair.get(name) == (None if damaged else 0)
                if damaged and fault in ("quote", "unverified"):
                    assert finding.metrics.get(name) is None
                    assert finding.handoff_success is None
                else:
                    assert finding.metrics[name] == 1
        if fault in ("context", "allowance", "limits"):
            assert pair["raw.recovered"] == (None if damaged else 0)
