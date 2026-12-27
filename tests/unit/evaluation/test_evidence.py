"""Whole-case authorization and independent captured coordinates."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from hashlib import sha256
from typing import Literal

import pytest

import domain_kernel as dk
from development.public_api.consumers.evaluation import PROMISE, RECEIPTS, order_case, source
from domain_kernel import evaluation as ev


@dataclass
class RecordingHost:
    """An in-memory host with no external resolution path."""

    reads: list[ev.SourcePin] = field(default_factory=list)
    dispatched: list[str] = field(default_factory=list)
    changed: bool = False
    credential: str = field(default="HOST-CREDENTIAL-MARKER", repr=False)

    async def resolve(self, *, pin: ev.SourcePin) -> bytes:
        """Observe each read independently of validation success."""
        self.reads.append(pin)
        if self.changed:
            return b"Changed"
        return {"a": PROMISE, "b": RECEIPTS}[pin.source.value]

    async def exercise(
        self, *, case: ev.EvaluationCase, bindings: ev.SourceBindings, key: ev.Expectations
    ) -> None:
        """Record simulated dispatch only after preparation and binding."""
        prepared = await case.prepare(bindings=bindings)
        private = key.bind(case=prepared)
        for artifact in (case, prepared.input, private):
            assert self.credential.encode() not in artifact.serialize()
        self.dispatched.append("reader")
        self.dispatched.append("provider")


@pytest.mark.asyncio
async def test_authorize_all_before_any_read(key: ev.Expectations) -> None:
    host = RecordingHost()
    case = order_case()
    a, b = case.sources
    stale = replace(b, pin=replace(b.pin, revision=a.pin.revision))
    for forbidden in (b, stale):
        allowed = {a.pin: host} if forbidden == b else {a.pin: host, b.pin: host}
        for order in ((a, forbidden), (forbidden, a)):
            host.reads.clear()
            with pytest.raises(PermissionError, match="Unapproved"):
                await host.exercise(case=replace(case, sources=order), bindings=allowed, key=key)
            assert not host.reads
            assert not host.dispatched
    host.changed = True
    with pytest.raises(ValueError, match="Source revision mismatch"):
        await host.exercise(case=case, bindings={a.pin: host, b.pin: host}, key=key)
    assert host.reads == [a.pin]
    assert not host.dispatched
    host.changed = False
    host.reads.clear()
    await host.exercise(case=case, bindings={a.pin: host, b.pin: host}, key=key)
    assert host.reads == [a.pin, b.pin]
    assert host.dispatched == ["reader", "provider"]


@pytest.mark.asyncio
async def test_same_text_different_capture_and_record(key: ev.Expectations) -> None:
    raw = "číslo\r\nčíslo".encode()
    a, b = (
        source(name=name, content=raw, license_name=license_name)
        for name, license_name in (("x", "CC0"), ("y", "CC-BY"))
    )
    b = replace(b, permissions=("quote",))
    case = replace(order_case(), sources=(a, b), parser=ev.Parser(separator="\r\n"))
    reopened = ev.EvaluationCase.deserialize(payload=case.serialize())
    assert reopened.sources == (a, b)
    assert reopened.parser == ev.Parser(separator="\r\n")
    for item in reopened.sources:
        assert item.pin.revision.value == "sha256:" + sha256(raw).hexdigest()
    prepared = await reopened.prepare(bindings={a.pin: raw, b.pin: raw})
    first = prepared.locate(pin=a.pin, line=1)
    second = prepared.locate(pin=a.pin, line=2)
    other = prepared.locate(pin=b.pin, line=1)
    assert first.span == dk.DocumentSpan(start=0, end=5)
    assert second.span == dk.DocumentSpan(start=7, end=12)
    assert first.capture != other.capture
    assert first.capture == second.capture
    promise, receipt, join = key.required
    enough = ev.WitnessGroup(id=ev.WitnessGroupId(value="both"), members=(first, second))
    alternate = ev.WitnessGroup(id=ev.WitnessGroupId(value="other"), members=(other,))
    required = (
        replace(promise, witnesses=(enough, alternate)),
        replace(receipt, witnesses=(replace(alternate, id=ev.WitnessGroupId(value="receipt")),)),
        replace(join, witnesses=(replace(enough, id=ev.WitnessGroupId(value="join")),)),
    )
    updated = replace(key, required=required)
    valid = updated.bind(case=prepared)
    assert ev.BoundExpectations.deserialize(payload=valid.serialize()) == valid
    with pytest.raises(ValueError, match="Duplicate Locator"):
        _ = replace(enough, members=(first, first))
    with pytest.raises(ValueError, match="required evidence"):
        _ = replace(enough, members=())
    with pytest.raises(ValueError, match="Missing evidence"):
        _ = prepared.locate(pin=a.pin, line=4)
    for wrong in (
        replace(first, capture=other.capture),
        replace(first, line=2),
        replace(first, span=second.span),
        replace(first, pin=b.pin),
    ):
        invalid = replace(enough, members=(wrong,))
        erroneous = replace(
            updated, required=(replace(promise, witnesses=(invalid,)), *required[1:])
        )
        with pytest.raises(ValueError, match="capture or record"):
            _ = erroneous.bind(case=prepared)
    with pytest.raises(ValueError, match="Unknown evidence"):
        _ = key.bind(case=prepared)
    with pytest.raises(ValueError, match="Duplicate CaseSource"):
        _ = replace(case, sources=(a, a))


def test_exact_order_passages(prepared: ev.PreparedCase, key: ev.Expectations) -> None:
    a, b = prepared.case.sources
    assert prepared.locate(pin=a.pin, line=1).span == dk.DocumentSpan(start=0, end=34)
    assert prepared.locate(pin=b.pin, line=1).span == dk.DocumentSpan(start=0, end=24)
    assert prepared.locate(pin=b.pin, line=2).span == dk.DocumentSpan(start=25, end=49)
    left, right, join = key.required
    assert set(join.witnesses[0].members) == {
        left.witnesses[0].members[0],
        right.witnesses[0].members[0],
    }
    with pytest.raises(ValueError, match="Duplicate witness group"):
        _ = replace(key, required=(left, replace(right, witnesses=left.witnesses), join))
    with pytest.raises(ValueError, match="sufficient evidence"):
        _ = replace(left, witnesses=())


@pytest.mark.asyncio
@pytest.mark.parametrize("separator", ["\n", "\r\n"], ids=["lf", "crlf"])
async def test_sparse_and_repeated_witnesses_keep_exact_coordinates(
    key: ev.Expectations, separator: Literal["\n", "\r\n"]
) -> None:
    record = "číslo"
    raw = separator.join([record] * 1000).encode()
    item = source(name="records", content=raw, license_name="CC0")
    case = replace(order_case(), sources=(item,), parser=ev.Parser(separator=separator))
    prepared = await case.prepare(bindings={item.pin: raw})
    first = prepared.locate(pin=item.pin, line=1)

    def passage(line: int) -> ev.Locator:
        start = (line - 1) * (len(record) + len(separator))
        return replace(first, line=line, span=dk.DocumentSpan(start=start, end=start + len(record)))

    last = passage(1000)
    promise, receipt, join = key.required

    def supported(fact: ev.Observable, *members: ev.Locator) -> ev.Observable:
        return replace(fact, witnesses=(replace(fact.witnesses[0], members=members),))

    expected = replace(
        key,
        required=(
            supported(promise, last, passage(90)),
            supported(receipt, first),
            supported(join, first, last),
        ),
    )
    bound = expected.bind(case=prepared)
    assert bound.manifest(case=prepared).expectation_digest == bound.digest

    for wrong, message in (
        (replace(last, span=first.span), "capture or record mismatch"),
        (passage(1001), "Missing evidence line"),
    ):
        invalid = replace(expected, required=(*expected.required[:2], supported(join, wrong)))
        with pytest.raises(ValueError, match=message):
            _ = invalid.bind(case=prepared)
