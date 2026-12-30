"""Verify the procurement evaluation's evidence and accounting boundaries."""

from collections import Counter
from datetime import date
from pathlib import Path

import pytest
from pydantic_evals.reporting import TableResult

from benchmarks.diagnostics.metrics import procurement_credit
from benchmarks.evaluation import EvaluationError
from benchmarks.procurement import MeteredLuna, evaluate_procurement
from benchmarks.procurement_data import (
    Corpus,
    EvidenceKey,
    Fixture,
    KeySet,
    Packet,
    PacketKey,
    Question,
    Slot,
    Source,
    Target,
    choose_packets,
    validate_capture,
    visible_html,
)
from benchmarks.procurement_run import ATTEMPTS, PROFILE
from benchmarks.procurement_score import (
    Anchor,
    Blind,
    Campaign,
    CheckBinding,
    ClarificationGrade,
    Grade,
    Judgment,
    Judgments,
    Outcome,
    Proposal,
    ProposedRule,
    Review,
    Submission,
    SubmittedPacket,
    digest,
    fixture_passes,
    select_review,
    submission_campaign,
)
from domain_kernel import LangGraphDiscoveryGateway, LiteLLMGateway
from tests.support.inference import fixture_gateway


def test_visible_html_keeps_tables_and_drops_embedded_answers() -> None:
    fixture = (
        b'<table data-gold="secret"><tr><th colspan="2">Lot</th><td>Steel</td></tr></table>'
        b'<script type="application/ld+json">{"reference": "secret"}</script>'
        b"<p hidden>secret</p><p>Published &amp; signed</p>"
    )
    output = visible_html(content=fixture)
    assert b"secret" not in output
    assert b'<th colspan="2">Lot</th>' in output
    assert b"Published &amp; signed" in output


def test_pick_never_splits_groups_and_preserves_six_eighteen() -> None:
    groups = {
        stratum: [(f"{stratum}-{i}", f"{stratum}-group-{i}") for i in range(10)]
        for stratum in ("single", "linked", "buyer")
    }
    first = choose_packets(groups=groups, required_development="single-0")
    assert first == choose_packets(groups=groups, required_development="single-0")
    assert Counter(first.values()) == {"development": 6, "locked": 18}
    assert first["single-0"] == "development"


def test_grade_keeps_valid_extensions_and_counts_unrecovered_targets() -> None:
    review = Review(
        reviewer="reviewer-a",
        grades=(
            Grade(proposal="p1", verdict="match", target="required-1"),
            Grade(proposal="p2", verdict="extension"),
            Grade(proposal="p3", verdict="duplicate"),
        ),
    )
    required = {"required-1", "required-2"}
    proposals = {"p1", "p2", "p3"}
    review.verify_proposals(proposals=proposals, required=required)
    assert [g.credited for g in review.grades] == [True, True, False]
    assert required - {g.target for g in review.grades} == {"required-2"}
    match = review.grades[0]
    assert not match.model_copy(update={"unsupported_bound": True}).credited
    assert not match.model_copy(update={"lost_critical_condition": True}).credited


def test_grade_rejects_multi_credit() -> None:
    review = Review(
        reviewer="reviewer-a",
        grades=(
            Grade(proposal="p1", verdict="match", target="required-1"),
            Grade(proposal="p2", verdict="match", target="required-1"),
        ),
    )
    with pytest.raises(ValueError, match="one-to-one"):
        review.verify_proposals(proposals={"p1", "p2"}, required={"required-1"})


def test_keyed_optional_extension_earns_precision_credit_only() -> None:
    grade = Grade(proposal="extra", verdict="extension", target="optional-meaning")
    review = Review(reviewer="reviewer-a", grades=(grade,))
    required = {"required-meaning"}
    review.verify_proposals(
        proposals={"extra"}, required=required, optional=frozenset({"optional-meaning"})
    )
    assert grade.credited
    assert grade.target not in required


def test_offline_cli_has_no_network_requirement(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="missing"):
        validate_capture(path=tmp_path / "unavailable.pdf", expected="0" * 64)


def test_metering_preserves_v23_capability_and_sdk_retry_budget(tmp_path: Path) -> None:
    metered = MeteredLuna(provider=LiteLLMGateway(api_key="unused-in-offline-test"))
    staged = LangGraphDiscoveryGateway(
        gateway=fixture_gateway(metered),
        directory=tmp_path,
        profile=PROFILE,
        stage_max_attempts=ATTEMPTS,
    )
    assert staged.discovery_stage_attempts == ATTEMPTS


def test_functional_check_rejects_reversed_endpoint_roles() -> None:
    fixture = Fixture(
        id="separate-procurement-lots",
        question="cq",
        modelet="procurement-lot",
        slots=(
            Slot(name="process", kind="concept", target="procedure"),
            Slot(name="division", kind="concept", target="lot"),
            Slot(
                name="divides",
                kind="relationship",
                target="has_lot",
                endpoints=("process", "division"),
            ),
        ),
        graph="<urn:case:procedure> {{divides}} <urn:case:lot1> .",
        query="SELECT ?x WHERE { <urn:case:procedure> {{divides}} ?x . }",
        expected=(("urn:case:lot1",),),
    )
    procedure = Proposal(id="proc", title="Procedure", meaning="Procurement", kind="concept")
    lot = Proposal(id="lot", title="Lot", meaning="Subdivided scope", kind="concept")
    relation = Proposal(
        id="edge",
        title="Contains",
        meaning="A procedure contains a lot.",
        kind="relationship",
        source="proc",
        target="lot",
    )
    draft = Blind(id="blind-a", proposals=(procedure, lot, relation))
    binding = CheckBinding(
        fixture=fixture.id, slots={"process": "proc", "division": "lot", "divides": "edge"}
    )
    review = Review(
        reviewer="ontology-a",
        grades=(
            Grade(proposal="proc", verdict="match", target="procedure"),
            Grade(proposal="lot", verdict="match", target="lot"),
            Grade(proposal="edge", verdict="match", target="has_lot"),
        ),
    )
    assert fixture_passes(fixture=fixture, binding=binding, review=review, blind=draft)
    reversed_relation = relation.model_copy(update={"source": "lot", "target": "proc"})
    reversed_draft = draft.model_copy(update={"proposals": (procedure, lot, reversed_relation)})
    assert not fixture_passes(fixture=fixture, binding=binding, review=review, blind=reversed_draft)


def test_late_review_reuses_identical_local_content() -> None:
    draft = Blind(id="blind-a", clarifications=("Which policy applies?",))
    assert digest(blind=draft) == digest(blind=draft.model_copy(update={"id": "blind-b"}))


def test_independent_disagreement_requires_adjudication() -> None:
    first = Review(reviewer="a", grades=(Grade(proposal="p", verdict="extension"),))
    second = Review(reviewer="b", grades=(Grade(proposal="p", verdict="unsupported"),))
    judgment = Judgment(blind_id="blind-a", first=first, second=second)
    with pytest.raises(ValueError, match="third-party adjudication"):
        _ = select_review(judgment=judgment)
    resolution = first.model_copy(update={"reviewer": "c"})
    assert select_review(judgment=judgment.model_copy(update={"adjudication": resolution})) == (
        resolution
    )


def _award_packet() -> Packet:
    return Packet(
        id="award",
        procedure="p",
        buyer="Buyer",
        group="independent",
        stratum="single",
        split="development",
        published=date(2025, 7, 9),
        purpose="Model closure decisions",
        questions=(),
        sources=(
            Source(
                id="notice",
                file="notice.pdf",
                sha256="a" * 64,
                url="https://example.org/notice.pdf",
                publisher="Buyer",
                format="pdf",
                reuse="Test fixture",
            ),
        ),
    )


def _reviewed_counts(table: TableResult) -> dict[str, float]:
    (reviewed,) = (row for row in table.rows if row[2] is True)
    assert reviewed[1] == "complete"
    return {
        k: v
        for k, v in zip(table.columns[3:], reviewed[3:], strict=True)
        if isinstance(v, (int, float))
    }


def _clarification_score(
    *, blind: Blind, review: Review, expected: tuple[str, ...]
) -> dict[str, float]:
    packet = _award_packet()
    key = PacketKey(
        packet=packet.id,
        targets=tuple(
            Target(
                id=target,
                question="closure",
                kind="rule",
                meaning="Determine which decision occurred",
                disposition="clarification",
            )
            for target in expected
        ),
    )
    outcome = Outcome(
        packet=packet.id,
        arm="direct",
        complete=True,
        status="complete",
        blind=blind,
        local_sha256=digest(blind=blind),
        latency_seconds=1.0,
    )
    report = evaluate_procurement(
        corpus=Corpus(packets=(packet,)),
        keys=KeySet(corpus_sha256="public", packets=(key,)),
        campaign=Campaign(
            corpus_sha256="public", keys_sha256="key", split="development", outcomes=(outcome,)
        ),
        judgments=Judgments(
            packets=(
                Judgment(
                    blind_id=blind.id,
                    first=review,
                    second=review.model_copy(update={"reviewer": "other"}),
                ),
            )
        ),
    )
    arms = ("open", "late", "guided", "direct", "default-cap")
    assert len(report.rows) == len(arms)
    assert sum(row[1] == "absent" for row in report.rows) == len(arms) - 1
    return _reviewed_counts(report)


def test_clarification_score_penalizes_unnecessary_and_duplicate_questions() -> None:
    blind = Blind(
        id="case",
        clarifications=(
            "Was the lot closed after withdrawals or a finding of inadmissibility?",
            "Who is the buyer?",
            "Was it withdrawals or inadmissibility?",
        ),
    )
    review = Review(
        reviewer="a",
        grades=(),
        clarifications=(
            ClarificationGrade(index=1, verdict="match", target="closure"),
            ClarificationGrade(index=2, verdict="unnecessary"),
            ClarificationGrade(index=3, verdict="duplicate"),
        ),
    )
    score = _clarification_score(blind=blind, review=review, expected=("closure", "authority"))
    assert score["proposals"] == 0
    assert score["emitted_clarifications"] == len(blind.clarifications)
    assert score["expected_clarifications"] == len(("closure", "authority"))
    assert score["clarification_match"] == 1
    assert score["clarification_duplicate"] == 1
    assert score["clarification_unnecessary"] == 1


def test_missing_clarification_judgment_cannot_hide_an_extra_question() -> None:
    blind = Blind(id="case", clarifications=("Who is the buyer?",))
    review = Review(reviewer="a", grades=())
    with pytest.raises(EvaluationError, match="task failed"):
        _ = _clarification_score(blind=blind, review=review, expected=())


def test_external_graph_without_review_can_be_scored_on_the_same_key() -> None:
    packet = _award_packet()
    corpus = Corpus(packets=(packet,))
    key = PacketKey(
        packet=packet.id,
        targets=(
            Target(
                id="lot-result",
                question="closure",
                kind="concept",
                meaning="The reported outcome of a lot",
                disposition="required",
                evidence=(
                    EvidenceKey(
                        source="notice",
                        locator="page 1",
                        quote="The evening service lot closed without award.",
                    ),
                ),
            ),
            Target(
                id="closure",
                question="closure",
                kind="rule",
                meaning="The reason requires a buyer record",
                disposition="clarification",
            ),
        ),
    )
    legitimate = Proposal(
        id="a1",
        title="Lot result",
        meaning="The reported outcome of a lot",
        kind="concept",
        evidence=(
            Anchor(
                source="notice",
                revision=f"sha256:{packet.sources[0].sha256}",
                locator="page 1",
                quote="The evening service lot closed without award.",
            ),
        ),
    )
    unsupported = Proposal(id="a2", title="Guarantor", meaning="A guarantor", kind="concept")
    submission = Submission(
        corpus_sha256="public",
        split="development",
        packets=(SubmittedPacket(packet=packet.id, proposals=(legitimate, unsupported)),),
    )
    campaign = submission_campaign(submission=submission, corpus=corpus, keys_sha256="key")
    assert len(campaign.outcomes) == 1
    view = campaign.outcomes[0].blind
    assert view.proposals == (legitimate, unsupported)
    review = Review(
        reviewer="a",
        grades=(
            Grade(proposal="a1", verdict="match", target="lot-result"),
            Grade(proposal="a2", verdict="unsupported"),
        ),
    )
    report = evaluate_procurement(
        corpus=corpus,
        keys=KeySet(corpus_sha256="public", packets=(key,)),
        campaign=campaign,
        judgments=Judgments(
            packets=(
                Judgment(
                    blind_id=view.id,
                    first=review,
                    second=review.model_copy(update={"reviewer": "b"}),
                ),
            )
        ),
    )
    assert len(report.rows) == 1
    score = _reviewed_counts(report)
    assert score["required"] == score["recovered"] == score["correct"] == 1
    assert score["proposals"] == len(view.proposals)
    assert score["expected_clarifications"] == 1
    assert score["emitted_clarifications"] == 0


@pytest.mark.parametrize(("bound", "passes"), [(1, True), (0, False)])
def test_data_fixture_checks_the_bound_in_the_proposed_rule(*, bound: int, passes: bool) -> None:
    fixture = Fixture(
        id="specified-contract",
        question="cq",
        modelet="conditional-award",
        slots=(
            Slot(name="case", kind="concept", target="procedure"),
            Slot(name="contract", kind="concept", target="contract"),
            Slot(name="issued", kind="concept", target="signed"),
            Slot(
                name="has", kind="relationship", target="connects", endpoints=("case", "contract")
            ),
            Slot(name="rule", kind="rule", target="rule"),
        ),
        graph="<urn:case:signed-without-contract> a {{issued}} .",
        expected=False,
        shape=(
            "@prefix sh: <http://www.w3.org/ns/shacl#> . "
            "{{rule}} a sh:NodeShape ; sh:targetClass {{issued}} ; "
            "sh:property [ sh:path {{has}} ; sh:class {{contract}} ; sh:minCount 1 ] ."
        ),
    )
    rows = tuple(
        Proposal(id=ident, title=ident, meaning=ident, kind="concept")
        for ident in ("procedure", "contract", "signed")
    )
    edge = Proposal(
        id="connects",
        title="Records contract",
        meaning="A procedure records a signed contract.",
        kind="relationship",
        source="procedure",
        target="contract",
    )
    rule = Proposal(
        id="rule",
        title="Signed procedure records a contract",
        meaning="A signed procedure records at least one contract.",
        kind="rule",
        rule=ProposedRule(
            focus="procedure", relationship="connects", minimum=bound, applicable_class="signed"
        ),
    )
    proposed = (*rows, edge, rule)
    assert (
        fixture_passes(
            fixture=fixture,
            binding=CheckBinding(
                fixture=fixture.id, slots={s.name: s.target for s in fixture.slots}
            ),
            review=Review(
                reviewer="ontology-a",
                grades=tuple(Grade(proposal=p.id, verdict="match", target=p.id) for p in proposed),
            ),
            blind=Blind(id="blind", proposals=proposed),
        )
        == passes
    )


@pytest.mark.parametrize(("anchor", "hits"), [("A1", 2), ("A2", 1), ("unmapped", None)])
def test_procurement_requires_independent_evidence_for_each_occurrence(
    anchor: str, hits: int | None
) -> None:
    examples = (("lot", "No award", "A1"), ("reason", "Reason unknown", "A2"))
    packet = _award_packet().model_copy(
        update={"questions": tuple(Question(id=name, text=name) for name, _, _ in examples)}
    )
    targets = tuple(
        Target(
            id=name,
            question=name,
            kind="concept",
            meaning=value,
            disposition="required",
            evidence=()
            if anchor == "unmapped"
            else (EvidenceKey(source="notice", locator=cell, quote=value),),
        )
        for name, value, cell in examples
    )
    citations = tuple(
        Anchor(
            source="notice",
            revision="sha256:" + packet.sources[0].sha256,
            locator=cell,
            quote=value,
        )
        for _, value, cell in examples
    )
    proposals = tuple(
        Proposal(
            id=f"p{i}",
            title=name,
            kind="concept",
            meaning=value,
            evidence=(citations[1 if anchor == "A2" else i],),
        )
        for i, (name, value, _) in enumerate(examples)
    )
    corpus = Corpus(packets=(packet,))
    campaign = submission_campaign(
        submission=Submission(
            corpus_sha256="public",
            split="development",
            packets=(SubmittedPacket(packet=packet.id, proposals=proposals),),
        ),
        corpus=corpus,
        keys_sha256="key",
    )
    review = Review(
        reviewer="first",
        grades=tuple(Grade(proposal=p.id, verdict="match", target=p.title) for p in proposals),
    )

    result = evaluate_procurement(
        corpus=corpus,
        keys=KeySet(
            corpus_sha256="public", packets=(PacketKey(packet=packet.id, targets=targets),)
        ),
        campaign=campaign,
        judgments=Judgments(
            packets=(
                Judgment(
                    blind_id=campaign.outcomes[0].blind.id,
                    first=review,
                    second=review.model_copy(update={"reviewer": "other"}),
                ),
            )
        ),
    )
    measures = _reviewed_counts(result)
    assert measures.get("correct") == hits
    assert measures.get("recovered") == hits
    assert measures.get("supported_links") == hits
    if hits is None:
        assert measures["unmapped.missing_evidence"] == len(targets)


@pytest.mark.parametrize("variation", ["unused", "missing", "extension", "keyed", "unsupported"])
def test_optional_procurement_evidence_is_local_to_its_occurrence(variation: str) -> None:
    packet = _award_packet()
    examples = ("Lot closed", "Insufficient bids", "Three bidders")
    targets: list[Target] = []
    proposals: list[Proposal] = []
    grades: list[Grade] = []
    for i, value in enumerate(examples, 1):
        extra = i == len(examples)
        name = f"t{i}"
        key = EvidenceKey(source="notice", locator=f"A{i}", quote=value)
        if not extra or variation not in ("extension", "unsupported"):
            targets.append(
                Target(
                    id=name,
                    question="award",
                    kind="concept",
                    meaning=value,
                    disposition="optional" if extra else "required",
                    evidence=() if extra and variation != "keyed" else (key,),
                )
            )
        if extra and variation == "unused":
            continue
        anchor = Anchor(
            source=key.source,
            revision="sha256:" + packet.sources[0].sha256,
            locator=key.locator,
            quote=value,
        )
        proposal = Proposal(
            id=f"private-item-{i}",
            title=name,
            kind="concept",
            meaning=value,
            evidence=() if extra and variation == "unsupported" else (anchor,),
        )
        proposals.append(proposal)
        grades.append(
            Grade(
                proposal=proposal.id,
                target=None if extra and variation in ("extension", "unsupported") else name,
                verdict="match"
                if not extra
                else "unsupported"
                if variation == "unsupported"
                else "extension",
            )
        )
    scores = procurement_credit(
        packet=packet,
        key=PacketKey(packet=packet.id, targets=tuple(targets)),
        review=Review(reviewer="first", grades=tuple(grades)),
        blind=Blind(id="award", proposals=tuple(proposals)),
    )
    assert scores.get("recovered") == len(examples) - 1
    assert "private-item-" not in str(scores)
    assert scores["links"] == (2 if variation in ("unused", "unsupported") else 3)
    if variation in ("missing", "extension"):
        assert "correct" not in scores
        assert "supported_links" not in scores
        reason = "missing_evidence" if variation == "missing" else "extension"
        assert scores[f"unmapped.{reason}.p3"] == 1
    else:
        expected = 3 if variation == "keyed" else 2
        assert scores["correct"] == scores["supported_links"] == expected
        if variation == "unsupported":
            assert scores["unsupported.p3"] == 1


@pytest.mark.parametrize("mapped", [True, False])
def test_proposal_and_optional_relationship_ids_are_independent(*, mapped: bool) -> None:
    packet = _award_packet()
    targets: list[Target] = []
    proposals: list[Proposal] = []
    grades: list[Grade] = []
    for i, (name, value) in enumerate((("lot", "Lot closed"), ("reason", "Insufficient bids"))):
        key = EvidenceKey(source="notice", locator=f"row {i}", quote=value)
        targets.append(
            Target(
                id=name,
                question="results",
                kind="concept",
                meaning=value,
                disposition="required",
                evidence=(key,),
            )
        )
        proposal = Proposal(
            id=f"issued-{i}",
            title=f"label-{i}",
            kind="concept",
            meaning=value if mapped or i else "Unkeyed description",
            evidence=(
                Anchor(
                    source=key.source,
                    revision="sha256:" + packet.sources[0].sha256,
                    locator=key.locator,
                    quote=value,
                ),
            ),
        )
        proposals.append(proposal)
        grades.append(Grade(proposal=proposal.id, target=name, verdict="match"))
    targets.append(
        Target(
            id="count",
            question="results",
            kind="concept",
            meaning="Three bidders",
            disposition="optional",
            evidence=(),
        )
    )
    for name in ("lot-count", "issued-0", "lot-count"):
        relation = Target(
            id=name,
            question="results",
            kind="relationship",
            roles=("lot", "count"),
            meaning="Lot has three bidders",
            disposition="optional",
            evidence=(
                EvidenceKey(source="notice", locator="row 3", quote="Lot has three bidders"),
            ),
        )
        counts = procurement_credit(
            packet=packet,
            key=PacketKey(packet=packet.id, targets=(*targets, relation)),
            review=Review(reviewer="first", grades=tuple(grades)),
            blind=Blind(id="award", proposals=tuple(proposals)),
        )
        assert counts == {
            "unmapped.claim.t4": 1,
            "links": 2,
            **(
                {"correct": 2, "recovered": 2, "supported_links": 2}
                if mapped
                else {"unmapped.claim.p1": 1}
            ),
        }
