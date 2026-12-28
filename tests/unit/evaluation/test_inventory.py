"""One family per source lineage and immutable content-addressed writes."""

from __future__ import annotations

from dataclasses import replace
from graphlib import CycleError
from typing import TYPE_CHECKING

import pytest

import domain_kernel as dk
from development.public_api.consumers.evaluation import PROMISE, QUESTION, RECEIPTS, source
from domain_kernel import evaluation as ev
from tests.support.evaluation import digest, vector

if TYPE_CHECKING:
    from pathlib import Path


def negative() -> ev.Expectations:
    return ev.Expectations(
        required=(),
        alternatives=(),
        outcome=ev.Outcome.ABSTENTION,
        probes=(
            ev.Probe(
                id=ev.ProbeId(value="unknown"),
                kind=ev.ProbeKind.REQUIRE_UNCERTAINTY,
                question=QUESTION,
                detail="The order number is unknown.",
            ),
            ev.Probe(
                id=ev.ProbeId(value="unsupported"),
                kind=ev.ProbeKind.FORBID_JOIN,
                question=QUESTION,
                detail="Never infer a join to PO 27.",
            ),
        ),
        rubric=ev.Rubric(
            id=ev.RubricId(value="absent"), description="Require explicit uncertainty."
        ),
        out_of_scope=(ev.ObservableId(value="vendor"),),
    )


async def variant(
    parent: ev.EvaluationCase, *, label: str, receipt: bytes, promise: bytes = PROMISE
) -> ev.PreparedCase:
    first = source(name="a", content=promise, license_name="CC0")
    second = source(name="b", content=receipt, license_name="CC-BY")
    child = replace(
        parent, id=ev.CaseId(value=label), ancestry=(parent.id,), sources=(first, second)
    )
    return await child.prepare(bindings={first.pin: promise, second.pin: receipt})


@pytest.mark.asyncio
async def test_valid_negative_is_neither_empty_nor_unavailable(
    prepared: ev.PreparedCase, key: ev.Expectations
) -> None:
    child = await variant(
        prepared.case, label="negative", receipt=b"Arrived on 15 May.\nPO 72 arrived on 11 May."
    )
    abstention = negative()
    private = abstention.bind(case=child)
    assert ev.BoundExpectations.deserialize(payload=private.serialize()).expectations == abstention
    assert private.expectations.outcome is ev.Outcome.ABSTENTION
    assert private.expectations.required_denominator is None
    assert {p.kind for p in abstention.probes} == {
        ev.ProbeKind.REQUIRE_UNCERTAINTY,
        ev.ProbeKind.FORBID_JOIN,
    }
    with pytest.raises(ValueError, match="revision"):
        _ = key.bind(case=child)
    empty = ev.EmissionInventory(delivery=ev.Delivery.DELIVERED, kinds=())
    missing = replace(empty, delivery=ev.Delivery.MISSING)
    answered = replace(empty, delivery=ev.Delivery.ABSTAINED)
    assert len({empty.digest, missing.digest, answered.digest}) == len(ev.Delivery)
    assert empty.count(kind=dk.DefinitionKind.CONCEPT) == 0
    assert missing.count(kind=dk.DefinitionKind.CONCEPT) is None
    with pytest.raises(ValueError, match="Only delivered"):
        _ = replace(missing, kinds=(dk.DefinitionKind.CONCEPT,))
    with pytest.raises(ValueError, match="explicit abstention"):
        _ = replace(abstention, outcome=ev.Outcome.FACTS)


def inventory(*cases: ev.PreparedCase) -> ev.EvaluationInventory:
    keys = tuple(negative().bind(case=case) for case in cases)
    return ev.EvaluationInventory(
        cases=cases,
        keys=keys,
        manifests=tuple(key.manifest(case=case) for key, case in zip(keys, cases, strict=True)),
    )


@pytest.mark.asyncio
async def test_family_variants_and_references(prepared: ev.PreparedCase) -> None:
    root = await variant(prepared.case, label="negative", receipt=b"Arrived on 15 May.")
    root = replace(root, case=replace(root.case, ancestry=()))
    sibling = await variant(root.case, label="sibling", receipt=b"Delivery on 15 May.")
    translation = await variant(
        root.case,
        label="translation",
        promise=b"PO 27, livraison le 12 mai.",
        receipt=b"Recu le 15 mai.",
    )
    distraction = await variant(
        root.case, label="generated", receipt=b"Arrived on 15 May.\nPO 72 arrived on 11 May."
    )
    repeat = await variant(
        distraction.case, label="repeat-2", receipt=b"Arrived on 15 May.\nPO 72 arrived on 11 May."
    )
    repeat = replace(repeat, case=replace(repeat.case, track=ev.Track.SPECIALIST))
    valid = inventory(root, sibling, translation, distraction, repeat)
    valid.validate()
    assert {case.case.track for case in valid.cases} == set(ev.Track)
    assert repeat.input.digest == distraction.input.digest
    assert repeat.case.id != distraction.case.id
    assert ev.EvaluationCase.deserialize(payload=repeat.case.serialize()).ancestry == (
        distraction.case.id,
    )
    for split in ev.Split:
        allocated = replace(root.case, split=split)
        assert ev.EvaluationCase.deserialize(payload=allocated.serialize()).split == split
    renamed = replace(sibling.case, id=ev.CaseId(value="renamed"), split=ev.Split.VALIDATION)
    with pytest.raises(ValueError, match="allocation"):
        inventory(root, replace(sibling, case=renamed)).validate()
    with pytest.raises(ValueError, match="lineage"):
        inventory(
            root,
            replace(sibling, case=replace(renamed, ancestry=(), family=ev.FamilyId(value="new"))),
        ).validate()
    with pytest.raises(ValueError, match="parent case"):
        inventory(root, repeat).validate()
    with pytest.raises(CycleError):
        inventory(
            replace(root, case=replace(root.case, ancestry=(sibling.case.id,))), sibling
        ).validate()
    with pytest.raises(ValueError, match="case revision"):
        replace(valid, cases=tuple(item for item in valid.cases if item != sibling)).validate()
    with pytest.raises(ValueError, match="expectation revision"):
        replace(valid, keys=valid.keys[1:]).validate()
    manifest = valid.manifests[0]
    with pytest.raises(ValueError, match="Inconsistent scoring"):
        replace(
            valid, manifests=(replace(manifest, input_digest=digest(b"bad")), *valid.manifests[1:])
        ).validate()
    wrong = replace(negative().probes[0], question=dk.QuestionId(value="absent"))
    with pytest.raises(ValueError, match="Unknown competency question"):
        _ = replace(negative(), probes=(wrong,)).bind(case=root)


@pytest.mark.asyncio
async def test_revision_history_and_order(
    tmp_path: Path, prepared: ev.PreparedCase, key: ev.Expectations
) -> None:
    store = ev.EvaluationFiles(directory=tmp_path)
    private = key.bind(case=prepared)
    manifest = private.manifest(case=prepared)
    results = b"synthetic prior result"
    old = [vector(name) for name in ("case", "input", "key", "manifest")] + [results]
    for content in old:
        store.write(payload=content, digest=digest(content))
    corrected = replace(key, rubric=replace(key.rubric, selection=ev.Selection.BLIND_ADJUDICATION))
    revised = corrected.bind(case=prepared)
    expected = vector("key").replace(b'"whole_case"', b'"blind_adjudication"')
    assert revised.serialize() == expected
    assert revised.digest == digest(expected)
    next_manifest = revised.manifest(case=prepared)
    assert next_manifest.input_digest == manifest.input_digest
    assert next_manifest.case_revision == manifest.case_revision
    assert next_manifest.expectation_digest != manifest.expectation_digest
    assert next_manifest.rubric_digest != manifest.rubric_digest
    ev.EvaluationInventory(
        cases=(prepared,), keys=(private, revised), manifests=(manifest, next_manifest)
    ).validate()
    for artifact in (revised, next_manifest):
        store.write(payload=artifact.serialize(), digest=artifact.digest)
    for content in old:
        assert store.read(digest=digest(content)) == content
    a, b = prepared.case.sources
    q1 = prepared.case.questions[0]
    q2 = ev.CaseQuestion(id=dk.QuestionId(value="q2"), text="Who approved?")
    for questions in ((q1, q2), (q2, q1)):
        changed = replace(prepared.case, questions=questions)
        saved = await changed.prepare(bindings={a.pin: PROMISE, b.pin: RECEIPTS})
        assert changed.id == prepared.case.id
        assert changed.family == prepared.case.family
        assert changed.digest != prepared.case.digest
        ordered = b'","'.join(q.text.encode() for q in questions)
        expected = vector("input").replace(q1.text.encode(), ordered)
        assert saved.input.serialize() == expected
        assert saved.input.digest == digest(expected)
        assert saved.input.digest != prepared.input.digest
        for artifact in (changed, saved.input, private.manifest(case=saved)):
            store.write(payload=artifact.serialize(), digest=artifact.digest)
        for content in old:
            assert store.read(digest=digest(content)) == content
    store.write(payload=results, digest=digest(results))
    with pytest.raises(ValueError, match="digest mismatch"):
        store.write(payload=b"overwrite", digest=digest(results))
    assert store.read(digest=digest(results)) == results
    occupied = tmp_path / digest(b"another").value.removeprefix("sha256:")
    _ = occupied.write_bytes(b"untouched")
    with pytest.raises(FileExistsError, match="Occupied"):
        store.write(payload=b"another", digest=digest(b"another"))
    assert occupied.read_bytes() == b"untouched"
    with pytest.raises(ValueError, match="Stored artifact"):
        _ = store.read(digest=digest(b"another"))
