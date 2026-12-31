"""Verify effective source scope and question-specific edits on the installed harness."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import date
from typing import TYPE_CHECKING, override

import pytest
from pydantic import JsonValue, TypeAdapter

from benchmarks.diagnostics.freight import ISSUED, PAGE, PARSED, PROFILE, SOURCE, Script, packet
from benchmarks.diagnostics.parity import Material, Passage, Question, Role
from benchmarks.diagnostics.reconstruction import reconstruct
from benchmarks.diagnostics.recording import Conditions, Recorder, Specification, Work
from benchmarks.diagnostics.study import recorded_path
from benchmarks.diagnostics.trace import Key, Reading, Stage, Trace, fingerprint
from benchmarks.procurement_data import Question as CallerQuestion
from benchmarks.procurement_run import run_packet
from domain_kernel import Client, ClientConfiguration
from domain_kernel.discovery.application.errors.dispatch_denied_error import DispatchDeniedError
from domain_kernel.discovery.application.errors.inference_error import InferenceError
from domain_kernel.discovery.application.errors.truncated_response_error import (
    TruncatedResponseError,
)
from domain_kernel.discovery.application.results.truncated_response import TruncatedResponse
from domain_kernel.shared.errors.resource_limit_error import ResourceLimitError
from tests.support.diagnostic_freight import check_freight_veto, freight_study

if TYPE_CHECKING:
    from pathlib import Path

    from benchmarks.diagnostics.trace import Arm
    from benchmarks.procurement_data import Packet
    from benchmarks.procurement_score import Blind
    from domain_kernel import ModelRequest, ModelResponse

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
OLD = b"quote,invoice\nArchive estimate USD 10,Archive charge USD 12\n"
OLD_PIN = "43b754049a5994f414c1f43982aaddc14eab501ccf2e63dda753993621b4bffa"
PAGE_PIN = Passage(
    parsed=PARSED,
    issued=ISSUED,
    citations="ded6702ff2e48ff7202d57003cd69547141c35daeee1ecb7a252aa6fd4cc4a98",
)
OLD_GROUP = Passage(
    parsed="dd16a6718821a964bb305a120e7598e97a995c6730bcd0ac7099c2519d29ff72",
    issued="49320eba7cb1876338af0708596fd2de53b5fe05f9c0cc956e611e80030ff753",
    citations="34ae8c03de4352fdeeb2ca131fceccfec6153eeb2da74ff253d828376c00cd23",
)
ROLE = Role(
    role="observed_practice",
    publisher="warehouse",
    effective_from=None,
    effective_until=None,
    supersedes=None,
)
_OBJECT = TypeAdapter(dict[str, JsonValue])


def _map(case: Packet, *, prior: bool) -> Material:
    roles = (ROLE,)
    if prior:
        roles = (
            ROLE.model_copy(
                update={
                    "source": "page",
                    "revision": SOURCE,
                    "effective_from": "2026-01-01",
                    "supersedes": "prior",
                }
            ),
            ROLE.model_copy(
                update={
                    "source": "prior",
                    "revision": OLD_PIN,
                    "effective_from": "2025-01-01",
                    "effective_until": "2025-12-31",
                }
            ),
        )
    return Material(
        variant="linked" if prior else "two",
        purpose="Track freight billing.",
        as_of="2026-01-01",
        questions=tuple(Question(id=q.id, text=q.text) for q in case.questions),
        roles=roles,
        passages=(PAGE_PIN, OLD_GROUP) if prior else (PAGE_PIN,),
    )


async def _observe(
    tmp_path: Path, case: Packet, material: Material, arm: Arm, script: Script
) -> tuple[Work, Blind]:
    root = tmp_path / "inputs"
    root.mkdir(mode=0o700)
    _ = (root / "page.csv").write_bytes(PAGE)
    if len(case.sources) > 1:
        _ = (root / "old.csv").write_bytes(OLD)
    provider = Recorder(transport=script)
    (outcome,) = await run_packet(
        packet=case,
        arm=arm,
        root=root,
        workspace=tmp_path,
        provider=provider,
        pack=None,
        profile=PROFILE.name,
    )
    attempts = tuple(provider.attempts)
    work = Work(
        arm=arm,
        conditions=Conditions(
            profile=PROFILE,
            evidence=SOURCE,
            questions=material.question_pin(),
            schema_meaning=PARSED,
            retrieval=material.digest(),
            order=1,
            work="cold",
        ),
        attempts=attempts,
        transport_identities=tuple(a.identity for a in attempts),
        transport_endpoints=tuple(fingerprint(b"in-process") for _ in attempts),
        effective_output_limits=None,
        cost_micro_usd=0,
        context_tokens=None,
        elapsed_ns=sum(a.elapsed_ns for a in attempts),
        terminal="complete" if outcome.complete else "incomplete",
        reason=outcome.status,
    )
    return work, outcome.blind


@pytest.mark.parametrize("arm", ["open", "direct"])
async def test_superseded_dates_and_revisions_survive_independent_rebuild(
    tmp_path: Path, arm: Arm
) -> None:
    assert fingerprint(OLD) == OLD_PIN
    original = packet()
    source = original.sources[0]
    current = source.model_copy(update={"effective_from": date(2026, 1, 1), "supersedes": "prior"})
    prior = source.model_copy(
        update={
            "effective_from": date(2025, 1, 1),
            "effective_until": date(2025, 12, 31),
            "id": "prior",
            "sha256": OLD_PIN,
            "url": "urn:synthetic:prior",
            "file": "old.csv",
        }
    )
    case = original.model_copy(update={"sources": (current, prior)})
    material = Material.model_validate_json(_map(case, prior=True).model_dump_json())
    work, _ = await _observe(tmp_path, case, material, arm, Script(mode="positive"))
    assert work.terminal == "complete"
    assert material.matches(work, extraction_only=True)
    proof = await reconstruct(
        packet=case, root=tmp_path / "inputs", workspace=tmp_path / "rebuilt", work=work
    )
    assert proof.complete
    assert proof.matches(work)
    role, other = material.roles
    for change in ({"effective_from": "2025-01-01"}, {"supersedes": None}, {"revision": PARSED}):
        different = material.model_copy(update={"roles": (role.model_copy(update=change), other)})
        assert not different.matches(work, extraction_only=True)


class _TwoQuestions(Script):
    @override
    async def generate(self, *, request: ModelRequest) -> ModelResponse:
        reply = await super().generate(request=request)
        frame = _OBJECT.validate_json(request.context_json or "{}")
        if frame.get("review_pass") != "whole-graph":
            return reply
        data = _OBJECT.validate_json(reply.output_json)
        checks = data["checks"]
        assert isinstance(checks, list)
        assert isinstance(checks[0], dict)
        checks.append(
            {
                **checks[0],
                "facet_id": 2,
                "status": "supported",
                "links": [],
                "reason": "Both values are present.",
            }
        )
        return replace(reply, output_json=json.dumps(data))


async def test_repair_uses_only_the_question_with_a_grounded_gap(tmp_path: Path) -> None:
    single = packet()
    second = CallerQuestion(id="other", text="Which figures occur on the page?")
    case = single.model_copy(update={"questions": (*single.questions, second)})
    material = _map(case, prior=False)
    work, _ = await _observe(tmp_path, case, material, "open", _TwoQuestions(mode="targeted"))
    assert work.terminal == "complete"
    first, whole, targeted = work.attempts
    assert targeted.stage == "targeted"
    _check_receipts(work)
    proof = await reconstruct(
        packet=case, root=tmp_path / "inputs", workspace=tmp_path / "rebuilt", work=work
    )
    assert proof.complete
    assert material.matches(work, extraction_only=True)
    assert material.matches(work, extraction_only=False)
    policy = Specification.from_payload(targeted.request_bytes, selected_window=True)
    assert not work.binding_issues(
        expected=work.conditions,
        stages=(first.spec, whole.spec, policy),
        extraction_only=False,
        reconstruction=proof,
    )
    request = _OBJECT.validate_json(targeted.request_bytes)
    context = request["context_json"]
    assert isinstance(context, str)
    frame = _OBJECT.validate_json(context)
    assert frame["question_scope"] == {"charges": single.questions[0].text}
    changed = {
        **frame,
        "question_scope": {"other": second.text},
        "question_targets": [{"facet_id": 2, "question_id": "other", "text": second.text}],
    }
    request["context_json"] = json.dumps(changed)
    replaced = targeted.model_copy(update={"request_bytes": json.dumps(request)})
    relabelled = work.model_copy(update={"attempts": (first, whole, replaced)})
    assert not material.matches(relabelled, extraction_only=False)
    assert not proof.matches(relabelled)
    assert Specification.from_payload(replaced.request_bytes, selected_window=True) == policy
    _reject_wrong_targets(work, material)


def _reject_wrong_targets(work: Work, material: Material) -> None:
    first, whole, targeted = work.attempts
    primary, extra = (
        {"facet_id": i, "question_id": q.id, "text": q.text}
        for i, q in enumerate(material.questions, 1)
    )
    for original, targets in (
        (whole, [extra, primary]),
        (whole, [primary]),
        (targeted, []),
        (targeted, [primary, extra]),
        (targeted, [extra, primary]),
    ):
        body = _OBJECT.validate_json(original.request_bytes)
        context = body["context_json"]
        assert isinstance(context, str)
        modified = {**_OBJECT.validate_json(context), "question_targets": targets}
        body["context_json"] = json.dumps(modified)
        replacement = original.model_copy(update={"request_bytes": json.dumps(body)})
        calls = (first, replacement, targeted) if original == whole else (first, whole, replacement)
        assert not material.matches(
            work.model_copy(update={"attempts": calls}), extraction_only=False
        )


def _check_receipts(work: Work) -> None:
    first, whole, targeted = work.attempts

    def mark(question: str, *, include: bool) -> Trace:
        key = Key(
            family="freight",
            variant="two",
            source=SOURCE,
            parser=PARSED,
            capture=PARSED,
            question=question,
            arm="open",
            profile=PROFILE.name,
            run="scope-control",
            observable="charge",
            origin="synthetic",
        )
        passes = {Stage.RAW: first, Stage.AUTOMATED: whole}
        if include:
            passes[Stage.REPAIR] = targeted
        return Trace.collect(
            key=key,
            expected=("charge",),
            grounded_gap=include,
            readings={
                stage: Reading(
                    value=("charge",),
                    receipt=attempt.identity,
                    evidence="stipulated receipt control",
                    elapsed_ns=None,
                )
                for stage, attempt in passes.items()
            },
        )

    gap = mark("charges", include=True)
    other = mark("other", include=False)
    assert recorded_path(work=work, traces=(gap, other))
    assert not recorded_path(work=work, traces=(gap, mark("other", include=True)))
    assert not recorded_path(work=work, traces=(mark("charges", include=False), other))


class _FailedEdit(Script):
    failure: str = "truncated"
    fragment: str | None = "{"

    @override
    async def generate(self, *, request: ModelRequest) -> ModelResponse:
        if request.provider_stage != "schema-compact-repair":
            return await super().generate(request=request)
        self.arrivals.append(request)
        if self.failure == "inference":
            raise InferenceError(message="Synthetic review failure")
        if self.failure == "retry":
            raise InferenceError(retryable=True)
        if self.failure == "denial":
            raise DispatchDeniedError(retryable=True)
        if self.failure == "resource":
            raise ResourceLimitError
        raise TruncatedResponseError(
            response=TruncatedResponse(
                fragment=self.fragment,
                model_id=PROFILE.model,
                provider_request_id="interrupted",
                provider_endpoint=PROFILE.endpoint,
                input_tokens=8,
                output_tokens=1,
            )
        )


@pytest.mark.parametrize(
    ("failure", "fragment"),
    [
        ("truncated", "{"),
        ("truncated", None),
        ("inference", None),
        ("resource", None),
        ("retry", None),
        ("denial", None),
    ],
)
async def test_failed_edit_rebuild_keeps_the_actual_incomplete_handoff(
    tmp_path: Path, failure: str, fragment: str | None
) -> None:
    script = _FailedEdit(mode="conflated")
    script.failure, script.fragment = failure, fragment
    case = packet()
    material = _map(case, prior=False)
    study = freight_study(material)
    observed, original = await _observe(tmp_path, case, material, "open", script)
    assert observed.terminal == "incomplete"
    work = Work.model_validate_json(observed.model_dump_json())
    first, last = work.attempts
    assert [r.provider_stage for r in script.arrivals] == [first.spec.stage, last.spec.stage]
    limits = [(r.timeout_seconds, r.max_output_tokens) for r in script.arrivals]
    assert limits == [(300.0, 2048), (300.0, 2048)]
    assert last.stage == "whole-graph"
    assert last.raw == fragment
    assert not last.structured()
    assert "incomplete assignment" in work.consumption_issues(work.conditions)
    if failure == "retry":
        # The managed gateway treats this error as uncertain delivery, not a local refusal.
        assert not original.proposals
        assert last.status == "failed"
        with pytest.raises(ValueError, match="unavailable return"):
            _ = await reconstruct(
                packet=case, root=tmp_path / "inputs", workspace=tmp_path / "unknown", work=work
            )
        return
    proof = await reconstruct(
        packet=case, root=tmp_path / "inputs", workspace=tmp_path / "rebuilt", work=work
    )
    assert not proof.complete
    assert proof.matches(work)
    if failure == "resource":
        # The coordinated reader records an uncertain failure and admits no partial draft.
        assert last.status == "resource limit"
        assert not original.proposals
        assert not proof.terminal.proposals
        client = Client(config=ClientConfiguration(base_dir=tmp_path / "sdk"))
        project = await client.get_project(name="discovery")
        model = await project.get_model(name="observed")
        (run,) = (await model.list_discovery_runs()).items
        history = await model.get_discovery_history(run_id=run.id)
        final = history.invocations[-1].requests[-1]
        assert last.request_id == f"{run.id.value}/{final.id}"
        assert final.attempts[-1].uncertain
        assert final.attempts[-1].outcome == "failed"
    else:
        assert [p.meaning for p in original.proposals] == ["Freight estimate USD 80"]
        await asyncio.to_thread(
            check_freight_veto, study=study, work=work, original=original, proof=proof
        )
        assert [p.meaning for p in proof.terminal.proposals] == ["Freight estimate USD 80"]
    assert not work.binding_issues(
        expected=work.conditions,
        stages=(first.spec, last.spec),
        extraction_only=True,
        reconstruction=proof,
    )
    assert len(script.arrivals) == len(work.attempts)
    if failure == "truncated":
        assert last.status == "truncated"
        unrelated = last.model_copy(update={"endpoint_digest": PARSED})
        changed = work.model_copy(update={"attempts": (first, unrelated)})
        assert not proof.matches(changed)
        with pytest.raises(ValueError, match="unavailable return"):
            _ = await reconstruct(
                packet=case, root=tmp_path / "inputs", workspace=tmp_path / "mismatch", work=changed
            )
