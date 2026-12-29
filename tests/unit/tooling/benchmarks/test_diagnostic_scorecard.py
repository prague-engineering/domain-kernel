"""Hand-counted synthetic observables. A proposal label alone earns no credit."""

from benchmarks.diagnostics.metrics import Reference, score_view
from benchmarks.diagnostics.trace import Stage, Trace
from benchmarks.diagnostics.views import Link, View
from benchmarks.procurement_data import EvidenceKey, Target
from benchmarks.procurement_score import Anchor, Proposal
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


def test_supported_alternative_extra_claim_and_wrong_citation() -> None:
    view = View(proposals=(VALID, EXTRA), clarifications=())
    stats = score_view(view, reference=KEY, links=(LINK,), source=PIN)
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
        invalid = score_view(
            View(proposals=(bad,), clarifications=()), reference=KEY, links=(LINK,), source=PIN
        )
        assert invalid.evidence.rate() == 0
        assert invalid.precision.rate() == 0
        assert not invalid.successful()


def test_absent_and_ambiguous_never_get_free_credit() -> None:
    empty = score_view(View(proposals=(), clarifications=()), reference=KEY, links=(), source=PIN)
    assert empty.precision.rate() is None
    assert empty.evidence.rate() is None
    assert empty.recall.rate() == 0
    assert not empty.successful()
    ambiguous = VALID.model_copy(update={"meaning": "95 could be a quote or a bill"})
    result = score_view(
        View(proposals=(ambiguous,), clarifications=()),
        reference=KEY,
        links=(LINK.model_copy(update={"quote": ambiguous.meaning}),),
        source=PIN,
    )
    assert result.unresolved == ("p1",)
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
    result = score_view(view, reference=expected, links=(LINK, question), source=PIN)
    assert result.abstention.rate() == 1
    assert result.successful()
    other = score_view(view, reference=KEY, links=(LINK,), source=PIN)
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
    assert not score_view(view, reference=KEY, source=PIN, links=(raw,)).successful()
    checked = raw.model_copy(update={"equivalence_basis": PIN})
    assert score_view(view, reference=KEY, source=PIN, links=(checked,)).successful()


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
