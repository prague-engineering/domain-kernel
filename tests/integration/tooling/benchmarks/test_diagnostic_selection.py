"""Exercise the actual long-window path and an O2 instruction counterexample offline."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING, override

import pytest
from pydantic import TypeAdapter

from benchmarks.diagnostics.freight import PAGE, PROFILE, Script, packet
from benchmarks.diagnostics.reconstruction import reconstruct
from benchmarks.diagnostics.recording import Conditions, Recorder, Specification, Work, envelope
from benchmarks.diagnostics.trace import fingerprint
from benchmarks.procurement_run import run_packet
from domain_kernel import ModelGateway, ModelRequest, ModelResponse
from domain_kernel.discovery.application.errors.truncated_response_error import (
    TruncatedResponseError,
)
from domain_kernel.discovery.application.results.truncated_response import TruncatedResponse

if TYPE_CHECKING:
    from pathlib import Path

    from benchmarks.procurement_data import Packet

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
    queries: tuple[str, ...] = ("freight",)
    hints: tuple[int, ...] = (1,)

    @override
    async def generate(self, *, request: ModelRequest) -> ModelResponse:
        if request.provider_stage != "schema-compact-orientation":
            return await super().generate(request=request)
        self.arrivals.append(request)
        return ModelResponse(
            output_json=json.dumps(
                {
                    "entries": [],
                    "focus": [
                        {"question_id": "charges", "queries": self.queries, "passages": self.hints}
                    ],
                }
            ),
            model_id=PROFILE.model,
        )


class _Interrupted(ModelGateway):
    @override
    async def generate(self, *, request: ModelRequest) -> ModelResponse:
        raise TruncatedResponseError(
            response=TruncatedResponse(
                fragment="{",
                model_id=PROFILE.model,
                provider_request_id=request.request_id,
                provider_endpoint="synthetic-alternate",
                input_tokens=8,
                output_tokens=1,
            )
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
    assert recorder.attempts[0].endpoint_digest is None
    assert recorder.attempts[1].endpoint_digest == fingerprint(b"in-process")
    separate = Recorder(transport=_Interrupted())
    with pytest.raises(TruncatedResponseError):
        _ = await separate.generate(request=overview)
    (truncated,) = separate.attempts
    assert truncated.status == "truncated"
    assert truncated.endpoint_digest == fingerprint(b"synthetic-alternate")
    assert "synthetic-alternate" not in truncated.model_dump_json()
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

    for hints in ((1,), (1, 9)):
        folder = tmp_path / str(len(hints))
        folder.mkdir(mode=0o700)
        await _vary_selection(
            case.model_copy(update={"sources": (source,)}), root, recorder, folder, hints
        )


def _windows(recorder: Recorder) -> tuple[Specification, ...]:
    return (
        recorder.attempts[0].spec,
        *(
            Specification.from_payload(a.request_bytes, selected_window=True)
            for a in recorder.attempts[1:]
        ),
    )


async def _vary_selection(
    case: Packet, root: Path, recorder: Recorder, tmp_path: Path, hints: tuple[int, ...]
) -> None:
    other = _Orientation(mode="positive")
    other.queries = ("freight", "freight")
    other.hints = hints
    replayed = Recorder(transport=other)
    different = tmp_path / "variation"
    different.mkdir(mode=0o700)
    (changed,) = await run_packet(
        packet=case,
        arm="open",
        root=root,
        workspace=different,
        provider=replayed,
        pack=None,
        profile=PROFILE.name,
    )
    assert changed.complete
    assert replayed.attempts[1].exchange() != recorder.attempts[1].exchange()
    assert (replayed.attempts[1].spec.groups == recorder.attempts[1].spec.groups) == (
        len(hints) == 1
    )
    assert replayed.attempts[1].spec != recorder.attempts[1].spec
    templates = _windows(recorder)
    assert _windows(replayed) == templates
    assert (
        Specification.from_payload(
            envelope(replace(other.arrivals[1], instructions="different")), selected_window=True
        )
        != templates[1]
    )
    work = Work(
        arm="open",
        conditions=Conditions(
            profile=PROFILE,
            evidence=SOURCE,
            questions=SOURCE,
            schema_meaning=SOURCE,
            retrieval=SOURCE,
            order=1,
            work="cold",
        ),
        attempts=tuple(replayed.attempts),
        transport_identities=tuple(
            f"{n}/{fingerprint(envelope(r).encode())}" for n, r in enumerate(other.arrivals, 1)
        ),
        transport_endpoints=tuple(fingerprint(b"in-process") for _ in other.arrivals),
        effective_output_limits=None,
        cost_micro_usd=0,
        context_tokens=None,
        elapsed_ns=sum(a.elapsed_ns for a in replayed.attempts),
        terminal="complete",
        reason="scripted",
    )
    proof = await reconstruct(packet=case, root=root, workspace=tmp_path / "replay", work=work)
    assert proof.complete
    assert not work.binding_issues(
        expected=work.conditions, stages=templates, extraction_only=False, reconstruction=proof
    )
    assert "changed request or model" in work.binding_issues(
        expected=work.conditions, stages=templates, extraction_only=True, reconstruction=proof
    )
    mixed = work.model_copy(update={"attempts": (work.attempts[0], *recorder.attempts[1:])})
    with pytest.raises(ValueError, match="Different SDK request"):
        _ = await reconstruct(packet=case, root=root, workspace=tmp_path / "mixed", work=mixed)
