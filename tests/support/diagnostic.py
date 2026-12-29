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
        critical_reviewed_gaps=(),
        minimum_usable=0.8,
        improvement=0.1,
        noninferiority=0.05,
        max_corrections=2,
        correction_s=180,
        active_s=600,
        elapsed_s=1200,
        cost_delta_micro_usd=50000,
        active_increase_s=0,
        elapsed_increase_s=0,
        interval="paired Hoeffding",
        confidence=0.95,
        half_width=0.05,
        incomplete="retain and withhold",
        tie="whole interval inside band",
        stopping="fixed assignments, no enlargement",
        family="all variants and repeats usable",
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
    reviewers = ("A", "B", "C", "D")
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
            reviewer=reviewer,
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
        register_digest=register().digest(),
        inventory=INVENTORY.digest(),
        methods=PIN,
        schema_meaning=PIN,
        task_and_tools=PIN,
        rubric=PIN,
        exclusions="only development",
        rule=rule(),
        profiles=(hosted, local),
        tasks=tasks,
        qualified=reviewers,
        graders=("judge1", "judge2", "arbiter"),
    )


def authority() -> Authority:
    key = plan().digest()
    maintainer = Approval(
        role="maintainer",
        signer="control",
        plan=key,
        signed_at=2,
        witnessed_at=3,
        receipt="receipt-a",
    )
    owner = Approval(
        role="domain owner",
        signer="control",
        plan=key,
        signed_at=2,
        witnessed_at=3,
        receipt="receipt-b",
    )
    return Authority(
        mode="synthetic",
        maintainer="control",
        domain_owner="control",
        released=(maintainer, owner),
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
