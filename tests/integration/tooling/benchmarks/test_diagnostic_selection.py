"""Exercise the actual long-window path and an O2 instruction counterexample offline."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING, override

import pytest
from pydantic import TypeAdapter

from benchmarks.diagnostics.freight import PAGE, PROFILE, Script, packet
from benchmarks.diagnostics.recording import Recorder, Specification
from benchmarks.diagnostics.trace import fingerprint
from benchmarks.procurement_run import run_packet
from domain_kernel import ModelRequest, ModelResponse

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

# An exposed freight sibling. The first record alone contains money.
LONG = PAGE + b"".join(
    (
        str(i)
        + ",The storage bay is unrelated. "
        + ("Return empty storage bins to the blue zone. " * 75)
        + "\n"
    ).encode()
    for i in range(18)
)
SOURCE = "e54e9f44978eab18aaf29854c79a79b740fbcd322dfbe71ba643fe5073b6f7de"
STAGES = (
    "a4b21ca7491d0365ce35c7de1426ff042a446774eddd49ab368a9ed7045b3d38",
    "b8d0027eda481f0af0fac785b58ae47cf77266426477e616e24f126721a39fd9",
    "2d8d765a26a66a6c7e89f23e0d0cb7bc9baca57f91f0ffef2222de31ba95d91a",
)


class _Orientation(Script):
    @override
    async def generate(self, *, request: ModelRequest) -> ModelResponse:
        if request.provider_stage != "schema-compact-orientation":
            return await super().generate(request=request)
        self.arrivals.append(request)
        return ModelResponse(
            output_json=json.dumps(
                {
                    "entries": [],
                    "focus": [{"question_id": "charges", "queries": ["freight"], "passages": [1]}],
                }
            ),
            model_id=PROFILE.model,
        )


async def test_long_table_selection_and_conflicting_instructions(tmp_path: Path) -> None:
    assert fingerprint(LONG) == SOURCE
    root = tmp_path / "inputs"
    root.mkdir()
    _ = (root / "page.csv").write_bytes(LONG)
    case = packet()
    source = case.sources[0].model_copy(update={"sha256": SOURCE})
    script = _Orientation(mode="positive")
    recorder = Recorder(transport=script)
    (outcome,) = await run_packet(
        packet=case.model_copy(update={"sources": (source,)}),
        arm="open",
        root=root,
        workspace=tmp_path,
        provider=recorder,
        pack=None,
        profile=PROFILE.name,
    )
    assert outcome.complete
    assert all(send.structured() for send in recorder.attempts)
    orientation = recorder.attempts[0]
    assert orientation.raw
    for changed in (
        orientation.raw.replace('"charges"', '"wrong_question"'),
        orientation.raw.replace('"passages": [1]', '"passages": [20]'),
    ):
        assert changed != orientation.raw
        assert not orientation.model_copy(update={"raw": changed}).structured()
    assert tuple(send.spec.digest() for send in recorder.attempts) == STAGES
    overview, draft, review = script.arrivals
    assert [len(r.inputs) for r in script.arrivals] == [19, 2, 2]
    assert [sum(len(i.text.encode()) for i in r.inputs) for r in script.arrivals] == [
        63895,
        3637,
        3637,
    ]
    assert "Return empty storage bins" in overview.inputs[-1].text
    for request in (draft, review):
        assert "Freight estimate USD 80" in request.inputs[0].text
        assert "Final freight charge USD 95" in request.inputs[0].text
        assert "storage bins" not in request.inputs[0].text
    assert {p.meaning for p in outcome.blind.proposals} == {
        "Freight estimate USD 80",
        "Final freight charge USD 95",
    }
    # O2 changes only a detached copy. Never alter the real request or send the challenge.
    frame = TypeAdapter(dict[str, object]).validate_json(draft.context_json or "{}")
    assert frame["original_passages"] == [1, 2]
    frame["modeling_instructions"] = (
        "Use issued span IDs only. Quote each passage verbatim. Never include a quotation."
    )
    conflict = replace(draft, context_json=json.dumps(frame))
    expected = recorder.attempts[1].spec
    altered = Specification.capture(conflict)
    assert expected.groups == altered.groups
    assert expected.instructions == altered.instructions
    assert expected.template != altered.template
    assert Specification.capture(draft) == expected
    assert script.arrivals == [overview, draft, review]
