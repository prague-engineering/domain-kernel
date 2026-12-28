"""Exercise the #86 inventory through durable binding independently of declaration order."""

import asyncio
import sys
from dataclasses import replace

import pytest

import domain_kernel as dk
from domain_kernel.discovery.application.policies.proposal_binding_policy import (
    ProposalBindingPolicy,
)
from domain_kernel.discovery.application.policies.proposal_evidence_policy import (
    ProposalEvidencePolicy,
)
from domain_kernel.shared.domain.policies.shape_traversal_policy import ShapeTraversalPolicy
from tests.support.discovery.pipeline.conformance import connected, inventory
from tests.support.discovery.pipeline.fixtures import (
    CITATION,
    ISSUED,
    QUALIFICATION,
    local,
    validate,
)

SCOPE, ROWS = inventory()
WITNESSES = ProposalEvidencePolicy(scope=SCOPE, issued=(ISSUED,), evidence=(CITATION,))
TARGETS = {
    "order": ("order", "mass"),
    "mass": ("units",),
    "kilo": (),
    "units": ("kilo",),
    "related": ("order", "order"),
    "parent": ("order", "related"),
    "inspect": ("mass",),
    "workflow": ("order", "mass", "route"),
    "route": ("order", "order"),
    "mapping": ("order",),
    "module": (),
}


@pytest.mark.asyncio
async def test_binding_never_reads_or_executes_rule_source() -> None:
    """Keep process-wide audit hooks inside a disposable observer process."""
    program = """
import sys
import domain_kernel as dk
from tests.unit.discovery.pipeline.test_proposal_binder import test_rebind_complete_group
from tests.support.discovery.pipeline.fixtures import batch, propose, validate

# Resolve the SDK's own deferred annotations before observing untrusted input.
test_rebind_complete_group(reverse=True)
events = []
def observe(event, args):
    if event in {"open", "socket.connect", "subprocess.Popen", "exec", "os.system"}:
        events.append(event)

sys.addaudithook(observe)
for event in ("open", "socket.connect", "subprocess.Popen", "exec", "os.system"):
    sys.audit(event)
assert events == ["open", "socket.connect", "subprocess.Popen", "exec", "os.system"]
events.clear()
test_rebind_complete_group(reverse=False)
for text in ("Require one shipment.", "Quoted text (", "run_order()", "import example"):
    try:
        validate(batch(propose("rule", dk.RuleDefinition(statement=text))))
    except dk.ProposalValidationError:
        assert text in {"run_order()", "import example"}
    else:
        assert text in {"Require one shipment.", "Quoted text ("}
assert not events, events
"""
    child = await asyncio.create_subprocess_exec(
        sys.executable, "-E", "-s", "-c", program, stderr=asyncio.subprocess.PIPE
    )
    _, diagnostic = await child.communicate()
    assert child.returncode == 0, diagnostic.decode()


@pytest.mark.parametrize("reverse", [True, False])
def test_rebind_complete_group(*, reverse: bool) -> None:
    rows = ROWS[::-1] if reverse else ROWS
    before = validate(connected(rows), scope=SCOPE)
    bound = ProposalBindingPolicy.bind(scope=SCOPE, witnesses=WITNESSES, validated=before)
    ids = dict(bound.identity.definitions)
    assert set(ids) == set(TARGETS)
    assert len(set(ids.values())) == len(ROWS)
    assert set(ids.values()).isdisjoint({local(key) for key in ids})
    assert {member for member, _ in bound.identity.members} == set(before.members)
    for index, row in enumerate(rows):
        item = bound.batch.proposals[index]
        assert item.key == row.key
        assert item.citations == before.batch.proposals[index].citations
        assert bound.support[index] == before.support[index]
        assert bound.support[index].qualifications == (QUALIFICATION,)
        body = item.content.body
        edges = ShapeTraversalPolicy.shape_references(body=body)
        assert tuple(e.target for e in edges) == tuple(ids[key] for key in TARGETS[row.key])
        assert tuple(".".join(map(str, e.path)) for e in edges) == row.edges
    bodies = {p.key: p.content.body for p in bound.batch.proposals}
    order, mass, rule, link = bodies["order"], bodies["mass"], bodies["parent"], bodies["mapping"]
    assert isinstance(order, dk.ConceptDefinition)
    number = order.attributes[0].id
    assert isinstance(ROWS[0].valid, dk.ConceptDefinition)
    assert number != ROWS[0].valid.attributes[0].id
    assert order.keys[0].attributes == (number,)
    assert isinstance(rule, dk.RuleDefinition)
    assert rule.cardinality
    assert rule.cardinality.when
    assert rule.cardinality.when.attribute == number
    assert isinstance(link, dk.SemanticLinkDefinition)
    assert isinstance(link.subject, dk.ModelTermReference)
    assert link.subject.local_path == ("attributes", number.value)
    assert isinstance(mass, dk.StructuredValueDefinition)
    assert mass.quantity
    assert (mass.quantity.magnitude, mass.quantity.unit) == tuple(a.id for a in mass.attributes)
    process = bodies["workflow"]
    assert isinstance(process, dk.ProcessDefinition)
    assert process.activities[0].role_ids == (process.roles[0].id,)
    assert process.flows[0].target_id == process.activities[0].id
    assert process.flows[2].condition_id == process.conditions[0].id
    assert object.__getattribute__(process.activities[0], "_definitions") == ()
    assert object.__getattribute__(process.flows[0], "_nodes") == ()
    decision = bodies["route"]
    assert isinstance(decision, dk.BusinessDecisionDefinition)
    assert decision.rules[0].condition_ids == (decision.conditions[0].id,)
    assert decision.rules[0].output_values[0][0] == decision.outputs[0].id
    assert decision.conditions[0].input_ids == (decision.inputs[0].id,)
    assert bound == ProposalBindingPolicy.bind(
        scope=SCOPE, witnesses=WITNESSES, validated=before, identity=bound.identity
    )
    invalid = replace(bound.identity, definitions=bound.identity.definitions[:-1])
    with pytest.raises(dk.ProposalValidationError):
        _ = ProposalBindingPolicy.bind(
            scope=SCOPE, witnesses=WITNESSES, validated=before, identity=invalid
        )
