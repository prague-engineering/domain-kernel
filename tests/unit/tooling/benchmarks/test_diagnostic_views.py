"""Check the model delivered to both panels, including references and extra claims."""

import pytest

from benchmarks.diagnostics.reconstruction import Reconstruction
from benchmarks.diagnostics.trace import Stage
from benchmarks.diagnostics.views import Kind, Link, Outputs, View
from benchmarks.procurement_score import Anchor, Blind, Proposal, ProposedRule
from tests.support.diagnostic_records import simulated_study, simulated_submission

SOURCE = (Anchor(source="shop", revision="original", locator="cell A1", quote="one levy per bill"),)


def _graph(prefix: str, *, reverse: bool = False) -> Blind:
    bill = Proposal(
        id=prefix + "bill", title="Bill", meaning="Bill issued", kind="concept", evidence=SOURCE
    )
    levy = Proposal(
        id=prefix + "levy", title="Levy", meaning="Charge incurred", kind="concept", evidence=SOURCE
    )
    edge = Proposal(
        id=prefix + "on",
        title="Applies to",
        meaning="Levy on bill",
        kind="relationship",
        source=bill.id if reverse else levy.id,
        target=levy.id if reverse else bill.id,
        conditions=("when issued",),
        evidence=SOURCE,
    )
    rule = Proposal(
        id=prefix + "count",
        title="Levy count",
        meaning="One levy per bill",
        kind="rule",
        rule=ProposedRule(
            focus=bill.id, relationship=edge.id, minimum=1, maximum=1, applicable_class=levy.id
        ),
        evidence=SOURCE,
    )
    return Blind(id=prefix, proposals=(bill, levy, edge, rule), clarifications=("Which bill?",))


def test_neutral_names_keep_role_direction_qualifiers_counts_and_exact_anchors() -> None:
    first = View.from_blind(_graph("first-"))
    other = _graph("elsewhere-")
    second = View.from_blind(
        other.model_copy(update={"proposals": tuple(reversed(other.proposals))})
    )
    assert first == second
    assert "first-" not in first.model_dump_json()
    assert first.grounded()
    assert first.digest() != View.from_blind(_graph("first-", reverse=True)).digest()
    by_title = {p.title: p for p in first.proposals}
    edge = by_title["Applies to"]
    assert edge.source == by_title["Levy"].id
    assert edge.target == by_title["Bill"].id
    assert edge.conditions == ("when issued",)
    rule = by_title["Levy count"].rule
    assert rule
    assert rule.minimum == rule.maximum == 1
    assert rule.focus == edge.target
    assert rule.relationship == edge.id
    assert rule.applicable_class == edge.source
    assert all(p.evidence == SOURCE for p in first.proposals)
    assert first.targets()[("clarification", 1)] == "Which bill?"


def test_unresolved_or_duplicate_graph_references_are_never_grounded() -> None:
    graph = _graph("input")
    bill, levy, edge, rule = graph.proposals
    for graph_items in ((bill, levy, rule), (levy, edge, rule), (bill, edge)):
        broken = View.from_blind(graph.model_copy(update={"proposals": graph_items}))
        assert not broken.grounded()
    with pytest.raises(ValueError, match="repeated proposal"):
        _ = View.from_blind(graph.model_copy(update={"proposals": (bill, bill)}))
    with pytest.raises(ValueError, match="Non-neutral"):
        _ = View(proposals=graph.proposals, clarifications=())


def test_reciprocal_relationships_and_rule_limits_break_ties_independently_of_runner_ids() -> None:
    primary = _graph("input")
    bill, levy, edge, rule = primary.proposals
    assert rule.rule
    inverse = edge.model_copy(
        update={"id": "inverse", "source": edge.target, "target": edge.source}
    )
    alternate = rule.model_copy(
        update={"id": "new", "rule": rule.rule.model_copy(update={"maximum": 2})}
    )
    combined = primary.model_copy(
        update={"proposals": (bill, levy, edge, inverse, rule, alternate)}
    )
    reversed_order = combined.model_copy(update={"proposals": tuple(reversed(combined.proposals))})
    first = View.from_blind(combined)
    assert first.grounded()
    assert first == View.from_blind(reversed_order)
    assert first.digest() != View.from_blind(primary).digest()


def test_indistinguishable_link_targets_require_independent_resolution() -> None:
    base = _graph("input")
    duplicate = base.proposals[0].model_copy(update={"id": "alternate"})
    with pytest.raises(ValueError, match="Indistinguishable"):
        _ = View.from_blind(base.model_copy(update={"proposals": (*base.proposals, duplicate)}))


def _conditional(*, value: int | bool) -> Blind:
    original = _graph("local-")
    item = original.proposals[-1]
    assert item.rule
    rule = item.rule.model_copy(update={"attribute": "holiday", "value": value})
    revised = item.model_copy(update={"rule": rule})
    graph = original.model_copy(update={"proposals": (*original.proposals[:-1], revised)})
    return Blind.model_validate_json(graph.model_dump_json())


@pytest.mark.parametrize(("before", "after"), [(True, 1), (False, 0), (1, 2)])
def test_rule_value_type_survives_rebuild_correction_and_reopen(
    *, before: int | bool, after: int | bool
) -> None:
    graph = _conditional(value=before)
    original = View.from_blind(graph)
    altered = View.from_blind(_conditional(value=after))
    assert original.digest() != altered.digest()
    outputs = Outputs(handoff=original, reviewed=original, reopened=original)
    row = simulated_submission(simulated_study().plan.tasks[0], 1)
    proof = Reconstruction(
        arm="open",
        exchanges=tuple(a.exchange() for a in row.work.attempts),
        complete=True,
        terminal=graph,
    )
    links = tuple(
        Link(
            question="q",
            observable=str((kind, i)),
            stage=stage,
            value=text,
            quote=text,
            kind=kind,
            position=i,
        )
        for stage in (Stage.RECONCILED, Stage.REVIEWED, Stage.REOPENED)
        for (kind, i), text in original.targets().items()
    )
    kinds: dict[tuple[str, str], Kind] = {(m.question, m.observable): m.kind for m in links}
    assert outputs.coverage(handoff=Stage.RECONCILED, links=links, kinds=kinds)
    assert proof.same_output(work=row.work, outputs=outputs)
    assert not row.model_copy(update={"outputs": outputs}).changed_by_reviewer()
    assert not proof.same_output(
        work=row.work, outputs=outputs.model_copy(update={"handoff": altered})
    )
    corrected = outputs.model_copy(update={"reviewed": altered})
    assert row.model_copy(update={"outputs": corrected}).changed_by_reviewer()
    reopened = outputs.model_copy(update={"reopened": altered})
    assert not reopened.coverage(handoff=Stage.RECONCILED, links=links, kinds=kinds)
