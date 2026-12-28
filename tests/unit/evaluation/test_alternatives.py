"""Hand-mapped orders-07 expectations and adverse output inventories. No matcher."""

from collections import Counter
from dataclasses import replace

import pytest

import domain_kernel as dk
from domain_kernel import evaluation as ev

_CONCEPT = dk.DefinitionKind.CONCEPT
_LINK = dk.DefinitionKind.RELATIONSHIP
_REQUIRED = {"promise", "receipt", "same-order"}


def test_one_complete_mapping_and_common_probes(
    key: ev.Expectations, prepared: ev.PreparedCase
) -> None:
    private = key.bind(case=prepared)
    frozen = ev.BoundExpectations.deserialize(payload=private.serialize()).expectations
    assert {fact.id.value: fact.meaning for fact in frozen.required} == {
        "promise": "12 May",
        "receipt": "15 May",
        "same-order": "PO 27",
    }
    assert frozen.required_denominator == len(_REQUIRED)
    assert frozen.rubric.selection is ev.Selection.WHOLE_CASE
    assert frozen.rubric.recall == "distinct_required_only"
    arms = {arm.id.value: arm for arm in frozen.alternatives}
    assert set(arms) == {"attributes", "events"}
    assert Counter(slot.kind for slot in arms["attributes"].slots) == {_CONCEPT: 1}
    assert Counter(slot.kind for slot in arms["events"].slots) == {_CONCEPT: 3, _LINK: 2}
    assert {
        name: {(item.observable.value, item.slot.value, item.role) for item in arm.assignments}
        for name, arm in arms.items()
    } == {
        "attributes": {
            ("promise", "order", "promised_date"),
            ("receipt", "order", "received_date"),
            ("same-order", "order", "number"),
        },
        "events": {
            ("promise", "promise", "date"),
            ("receipt", "receipt", "date"),
            ("same-order", "order", "number"),
            ("same-order", "promised_for", "order target"),
            ("same-order", "received_for", "order target"),
        },
    }
    checks = {probe.kind: probe for probe in frozen.probes}
    pair = (ev.ObservableId(value="promise"), ev.ObservableId(value="receipt"))
    assert checks[ev.ProbeKind.MUST_DIFFER].roles == pair
    assert checks[ev.ProbeKind.MUST_CO_REFER].roles == pair
    assert checks[ev.ProbeKind.FORBID_JOIN].detail == "Do not associate PO 72 with PO 27."
    assert checks[ev.ProbeKind.FORBID_EQUALITY].detail == "Do not equate the dates."
    assert checks[ev.ProbeKind.FORBID_CARDINALITY].detail == "Do not require exactly one receipt."
    assert all(probe.detail.encode() not in prepared.input.serialize() for probe in checks.values())


def test_incomplete_or_inconsistent_key_is_refused(key: ev.Expectations) -> None:
    attributes, events = key.alternatives
    promise, receipt, join = attributes.assignments
    missing = replace(attributes, assignments=(promise, join))
    unknown = ev.ObservableId(value="unknown")
    wrong = replace(attributes, assignments=(promise, receipt, replace(join, observable=unknown)))
    for invalid in (missing, wrong):
        with pytest.raises(ValueError, match="shared observable inventory"):
            _ = replace(key, alternatives=(events, invalid))
    with pytest.raises(ValueError, match="every declared slot"):
        _ = replace(attributes, assignments=(promise, events.assignments[1], join))
    with pytest.raises(ValueError, match="Duplicate observable assignment"):
        _ = replace(attributes, assignments=(promise, receipt, join, promise))
    merged = replace(attributes, assignments=(promise, replace(receipt, role=promise.role), join))
    with pytest.raises(ValueError, match="Distinct roles"):
        _ = replace(key, alternatives=(merged, events))
    with pytest.raises(ValueError, match="Unknown probe role"):
        _ = replace(key, probes=(replace(key.probes[0], roles=(unknown, promise.observable)),))
    with pytest.raises(ValueError, match="out of scope"):
        _ = replace(key, out_of_scope=(promise.observable,))


# Each row names an emitted concept and its fields, or a directed relationship
# and its endpoints. Keep expected credit hand-authored until #89.
type _Row = tuple[str, str, str]
_ATTRIBUTES = (
    ("order", "number", "PO 27"),
    ("order", "promised_date", "12 May"),
    ("order", "received_date", "15 May"),
)
_EVENTS = (
    ("order", "number", "PO 27"),
    ("promise", "date", "12 May"),
    ("receipt", "date", "15 May"),
)
_EDGES = (("promised_for", "promise", "PO 27"), ("received_for", "receipt", "PO 27"))
_FULL = ("promise", "receipt", "same-order")


@pytest.mark.parametrize(
    ("fields", "edges", "counts", "supported"),
    [
        pytest.param(_ATTRIBUTES, (), (1, 0), _FULL, id="attributes"),
        pytest.param(_EVENTS, _EDGES, (3, 2), _FULL, id="events"),
        pytest.param(
            _EVENTS,
            (("has_promise", "PO 27", "promise"), ("has_receipt", "PO 27", "receipt")),
            (3, 2),
            _FULL,
            id="inverse",
        ),
        pytest.param(
            (*_ATTRIBUTES[:2], _EVENTS[2]), (), (2, 0), ("promise",), id="incomplete-hybrid"
        ),
        pytest.param(
            (*_EVENTS, ("promise-copy", "date", "12 May")), _EDGES, (4, 2), _FULL, id="duplicate"
        ),
        pytest.param(
            (
                _ATTRIBUTES[0],
                ("order", "promised_date", "15 May"),
                ("order", "received_date", "12 May"),
            ),
            (),
            (1, 0),
            ("same-order",),
            id="swapped",
        ),
        pytest.param(
            (*_EVENTS[:2], ("receipt", "date", "11 May"), ("other", "number", "PO 72")),
            (_EDGES[0], ("received_for", "receipt", "PO 72")),
            (4, 2),
            ("promise",),
            id="wrong-join",
        ),
        pytest.param(
            (*_EVENTS, ("other-receipt", "date", "11 May")),
            _EDGES,
            (4, 2),
            _FULL,
            id="supported-extra",
        ),
        pytest.param(
            _EVENTS,
            (*_EDGES, ("exactly_one", "PO 27", "receipt")),
            (3, 3),
            _FULL,
            id="unsupported-extra",
        ),
        pytest.param((), (), (0, 0), (), id="empty"),
    ],
)
def test_actual_emissions_are_separate(
    key: ev.Expectations,
    fields: tuple[_Row, ...],
    edges: tuple[_Row, ...],
    counts: tuple[int, int],
    supported: tuple[str, ...],
) -> None:
    initial = key.serialize()
    concepts = {row[0] for row in fields}
    inventory = ev.EmissionInventory(
        delivery=ev.Delivery.DELIVERED, kinds=(_LINK,) * len(edges) + (_CONCEPT,) * len(concepts)
    )
    actual = ev.EmissionInventory.deserialize(payload=inventory.serialize())
    assert (actual.count(kind=_CONCEPT), actual.count(kind=_LINK)) == counts
    assert key.serialize() == initial
    assert set(supported) <= {fact.id.value for fact in key.required} == _REQUIRED
    assert key.required_denominator == len(_REQUIRED)
    assert len(set(supported)) == len(supported)


def test_swapped_roles_wrong_join_and_hybrid(key: ev.Expectations) -> None:
    attributes, events = key.alternatives
    promise, receipt, join = key.required
    probes = {probe.kind: probe for probe in key.probes}
    swapped = {"promised_date": "15 May", "received_date": "12 May"}
    assert probes[ev.ProbeKind.MUST_DIFFER].roles == (promise.id, receipt.id)
    assert swapped[attributes.assignments[0].role] == receipt.meaning
    assert swapped[attributes.assignments[1].role] == promise.meaning
    assert promise.meaning != receipt.meaning
    wrong = {"promised_for": "PO 27", "received_for": "PO 72"}
    assert probes[ev.ProbeKind.MUST_CO_REFER].roles == (promise.id, receipt.id)
    assert wrong["promised_for"] == join.meaning
    assert wrong["received_for"] != join.meaning
    assert wrong["received_for"] in probes[ev.ProbeKind.FORBID_JOIN].detail
    hybrid = {("order", "number"), ("order", "promised_date"), ("receipt", "date")}
    for arm in (attributes, events):
        assert not {(item.slot.value, item.role) for item in arm.assignments} <= hybrid
    inverse = replace(
        events,
        assignments=tuple(
            replace(item, role="order source") if item.role == "order target" else item
            for item in events.assignments
        ),
    )
    assert inverse != events
    assert replace(key, alternatives=(attributes, inverse)).required == key.required
