"""Fictitious records only. No human signatures or permission to run inference."""

import json

from benchmarks.diagnostics.protocol import (
    Approval,
    Authority,
    Fixture,
    Limits,
    Profile,
    Protocol,
    Register,
    Rule,
    Task,
)
from benchmarks.diagnostics.trace import INVENTORY, Arm

PIN = "1" * 64


def register() -> Register:
    return Register(
        revision="control-1",
        entries=(
            Fixture(
                family="mortgage",
                variant="one",
                ancestry=("template",),
                access=("creator",),
                recorded_at=1,
                rights="original control",
                rights_verified=True,
                ancestry_verified=True,
                custodian="host",
                author="author",
                categories=(
                    "instructions",
                    "roles",
                    "review-example",
                    "exception",
                    "negative",
                    "long-table",
                    "ambiguity",
                ),
                source=PIN,
                parser=PIN,
                capture=PIN,
                questions=PIN,
                inputs=PIN,
                expectations=PIN,
                negative_probes=PIN,
                split="development",
                exposed=True,
            ),
        ),
    )


def rule() -> Rule:
    return Rule(
        critical_errors=("reversal", "false payer"),
        critical_omissions=("holiday exception", "charge distinction"),
        checkpoint="automated handoff",
        max_repairs=1,
        uncertainty="retain and withhold",
        stopping="fixed assignments, no enlargement",
        rationale="Synthetic limit test",
    )


def plan() -> Protocol:
    limits = Limits(
        context_tokens=32768,
        per_send_input=24576,
        per_send_output=8192,
        calls=4,
        input_tokens=32768,
        output_tokens=32768,
        input_bytes=524288,
        output_bytes=524288,
        deadline_s=600,
        spend_micro_usd=221184,
    )
    hosted = Profile(
        name="mock-hosted",
        route="hosted",
        endpoint="example.invalid",
        model="model/a",
        decoding="fixed",
        limits=limits,
        cost_basis="test rates",
    )
    local = hosted.model_copy(
        update={"name": "mock-local", "route": "local", "endpoint": "offline"}
    )
    order: tuple[tuple[Profile, Arm, str], ...] = (
        (hosted, "open", "A"),
        (hosted, "direct", "B"),
        (local, "direct", "C"),
        (local, "open", "D"),
    )
    tasks = tuple(
        Task(
            variant="one",
            profile=profile.name,
            arm=arm,
            trial=1,
            blind_id=f"{ord(reviewer):024x}",
        )
        for profile, arm, reviewer in order
    )
    return Protocol(
        version="fixture-v1",
        mode="synthetic",
        scope="end-to-end",
        subject=PIN,
        build=PIN,
        register_digest=register().plan_digest(),
        inventory=INVENTORY.digest(),
        methods=PIN,
        schema_meaning=PIN,
        task_and_tools=PIN,
        rubric=PIN,
        exclusions="only development",
        rule=rule(),
        profiles=(hosted, local),
        tasks=tasks,
        executor="reader",
        verifier="verifier",
        reproduction=(),
        graders=("judge1", "judge2"),
    )


def authority() -> Authority:
    key = plan().digest()
    maintainer = Approval(
        signer="arbiter",
        plan=key,
        signed_at=2,
        witnessed_at=3,
        receipt="receipt-a",
    )
    return Authority(
        mode="synthetic",
        maintainer="arbiter",
        released=(maintainer,),
        prior_attempts=(),
        operator="reader",
        m11_receipt="primary-grant",
        m06_register=register().digest(),
        m11_protocol=key,
        assignment_time=4,
        expires_at=100,
        reproduction=False,
    )


def request_payload(stage: str) -> str:
    """Small original SDK-like packet for independent mismatch tests only."""
    return json.dumps(
        {
            "request_id": stage,
            "provider_stage": stage,
            "timeout_seconds": 600.0,
            "context_json": json.dumps({"attempt": 1, "purpose": "check charges"}),
            "response_schema_json": "{}",
            "instructions": "keep charges distinct",
            "inputs": [{"text": "estimated charge", "is_table": False}],
        }
    )
