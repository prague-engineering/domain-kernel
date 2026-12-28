"""Independent orders-07 vectors and the supported projection boundary."""

from __future__ import annotations

import asyncio
import sys
from dataclasses import asdict, replace
from typing import TYPE_CHECKING

import pytest
from hypothesis import given
from hypothesis import strategies as st

import domain_kernel as dk
from development.public_api.consumers.evaluation import (
    PROMISE,
    RECEIPTS,
    answers,
    cases,
    order_case,
)
from domain_kernel import evaluation as ev
from tests.support.evaluation import digest, vector

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.asyncio
async def test_public_case() -> None:
    await cases()


@pytest.mark.asyncio
async def test_independent_bytes_and_nested_mutation(tmp_path: Path, key: ev.Expectations) -> None:
    case = order_case()
    first, second = case.sources
    permissions = ["read", "cite"]
    sources = [replace(first, permissions=permissions), second]
    questions = list(case.questions)
    mutable = replace(case, sources=sources, questions=questions)
    prepared = await mutable.prepare(bindings={first.pin: PROMISE, second.pin: RECEIPTS})
    promise, receipt, join = key.required
    members = list(join.witnesses[0].members)
    group = replace(join.witnesses[0], members=members)
    facts = [promise, receipt, replace(join, witnesses=[group])]
    slots = list(key.alternatives[1].slots)
    arms = [replace(key.alternatives[1], slots=slots), key.alternatives[0]]
    private = replace(key, required=facts, alternatives=arms).bind(case=prepared)
    manifest = private.manifest(case=prepared)
    store = ev.EvaluationFiles(directory=tmp_path)
    artifacts = (
        ("case", mutable),
        ("input", prepared.input),
        ("key", private),
        ("manifest", manifest),
    )
    for name, value in artifacts:
        assert value.serialize() == vector(name)
        store.write(payload=value.serialize(), digest=value.digest)
    permissions.clear()
    sources.clear()
    questions.clear()
    members.clear()
    slots.clear()
    facts.clear()
    arms.clear()
    for original in (permissions, sources, questions, members, slots, facts, arms):
        assert not original
    for name, value in artifacts:
        expected = vector(name)
        identity = digest(expected)
        oracle = type(value).deserialize(payload=expected)
        reopened = type(value).deserialize(
            payload=store.read(digest=identity), expected_hash=identity
        )
        for actual in (value, reopened):
            assert actual == oracle
            assert actual.serialize() == expected
            assert actual.digest == digest(actual.serialize()) == identity
    assert private.expectations == key
    assert mutable == case


@pytest.mark.asyncio
async def test_private_markers_and_exact_consumer_value(
    prepared: ev.PreparedCase, key: ev.Expectations, tmp_path: Path
) -> None:
    fact, receipt, join = key.required
    witness = replace(fact.witnesses[0], id=ev.WitnessGroupId(value="PRIVATE-SELECTION"))
    corrected = replace(
        fact, meaning="PRIVATE-ANSWER", witnesses=(witness,), exclusions=("PRIVATE-METADATA",)
    )
    arm, other = key.alternatives
    mapping = replace(arm, id=ev.AlternativeId(value="PRIVATE-MAPPING"))
    probes = tuple(
        replace(p, detail="PRIVATE-FORBIDDEN") if p.kind is ev.ProbeKind.FORBID_JOIN else p
        for p in key.probes
    )
    alternate = replace(
        key,
        required=(corrected, receipt, join),
        alternatives=(mapping, other),
        probes=probes,
        rubric=replace(key.rubric, description="PRIVATE-RUBRIC"),
    )
    first = key.bind(case=prepared)
    second = alternate.bind(case=prepared)
    assert first.digest != second.digest
    markers = (
        b"PRIVATE-ANSWER",
        b"PRIVATE-METADATA",
        b"PRIVATE-MAPPING",
        b"PRIVATE-FORBIDDEN",
        b"PRIVATE-RUBRIC",
        b"PRIVATE-SELECTION",
    )
    assert all(marker in second.serialize() for marker in markers)
    requests: list[ev.ExecutionInput] = []
    for path, private in (
        ("PRIVATE-PATH", first),
        ("PRIVATE-ANSWER.json", second),
        ("other", second),
    ):
        files = ev.EvaluationFiles(directory=tmp_path / path)
        files.write(payload=private.serialize(), digest=private.digest)
        a, b = prepared.case.sources
        fresh = await prepared.case.prepare(bindings={a.pin: PROMISE, b.pin: RECEIPTS})
        manifest = private.manifest(case=fresh)
        assert manifest.expectation_digest == digest(private.serialize())
        assert files.read(digest=manifest.expectation_digest) == private.serialize()
        assert manifest.input_digest == digest(vector("input"))
        requests.append(fresh.input)
    assert first.manifest(case=prepared) != second.manifest(case=prepared)
    for request in requests:
        assert asdict(request) == {
            "format": "evaluation.input.v1",
            "parser": {"separator": "\n", "format": "utf8-lines-v1"},
            "sources": (PROMISE.decode(), RECEIPTS.decode()),
            "questions": ("Which dates can a buyer compare for one order?",),
            "context": ("PO means purchase order.",),
        }
        assert request.serialize() == vector("input")
        for marker in (
            *markers,
            b"PRIVATE-PATH",
            first.digest.value.encode(),
            second.digest.value.encode(),
        ):
            assert marker not in request.serialize()


@pytest.mark.asyncio
async def test_only_permitted_content_affects_projection(key: ev.Expectations) -> None:
    case = order_case()
    a, b = case.sources
    named = replace(
        a,
        pin=replace(a.pin, source=dk.SourceId(value="PRIVATE-12-May.txt")),
        rights="PRIVATE-RIGHTS",
    )
    renamed = replace(case, sources=(named, b), id=ev.CaseId(value="PRIVATE-METADATA"))
    request = await renamed.prepare(bindings={named.pin: PROMISE, b.pin: RECEIPTS})
    assert request.input.serialize() == vector("input")
    changed = replace(case, context=("12 May belongs in this glossary.",))
    prepared = await changed.prepare(bindings={a.pin: PROMISE, b.pin: RECEIPTS})
    assert prepared.input.context == changed.context
    assert prepared.input.digest != digest(vector("input"))
    assert key.bind(case=prepared).serialize() == vector("key")


@pytest.mark.parametrize(
    "field",
    [
        "answer",
        "rubric_digest",
        "evidence",
        "metadata",
        "path",
        "filename",
        "credentials",
        "resolver",
        "plugin",
        "python",
        "$ref",
    ],
)
def test_closed_artifacts_never_load_code(
    field: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = tmp_path / "ran"
    module = "dk88_benign_import_sentinel"
    _ = (tmp_path / f"{module}.py").write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).touch()\n"
    )
    monkeypatch.setattr(sys, "path", [str(tmp_path), *sys.path])
    extra = f'"{field}":"{module}",'.encode()
    for name, kind in (
        ("case", ev.EvaluationCase),
        ("key", ev.BoundExpectations),
        ("input", ev.ExecutionInput),
    ):
        valid = vector(name)
        for invalid in (
            valid.replace(b"{", b"{" + extra, 1),
            valid.replace(b".v1", b".v2"),
            valid.replace(b"{", b'{"format":"duplicate",', 1),
        ):
            with pytest.raises(ValueError, match=r"fields or version|unique fields"):
                _ = kind.deserialize(payload=invalid)
    assert not marker.exists()
    assert module not in sys.modules


def test_wrong_nominal_type_and_host_object() -> None:
    case = order_case()
    with pytest.raises(ValueError, match="fields or version"):
        _ = replace(case, id=dk.QuestionId(value="delivery-dates"))
    with pytest.raises(TypeError):
        _ = replace(case, context=(object(),))
    with pytest.raises(ValueError, match="expected bytes"):
        _ = ev.EvaluationCase.deserialize(
            payload=vector("case"), expected_hash=digest(vector("input"))
        )


@given(
    private_note=st.text(alphabet=st.characters(exclude_categories=("Cs",)), max_size=32),
    permute=st.permutations(("promise", "receipt", "same-order")),
)
def test_private_edits_and_permutations(private_note: str, permute: list[str]) -> None:
    case = order_case()
    a, b = case.sources
    prepared = asyncio.run(case.prepare(bindings={a.pin: PROMISE, b.pin: RECEIPTS}))
    key = answers(prepared=prepared)
    facts = {fact.id.value: fact for fact in key.required}
    reordered = replace(key, required=[facts[name] for name in permute])
    assert reordered.bind(case=prepared).serialize() == vector("key")
    corrected = replace(
        reordered, rubric=replace(key.rubric, description="Updated " + private_note)
    )
    private = corrected.bind(case=prepared)
    assert private.digest != digest(vector("key"))
    assert prepared.input.serialize() == vector("input")
    assert private.manifest(case=prepared).input_digest == digest(vector("input"))
