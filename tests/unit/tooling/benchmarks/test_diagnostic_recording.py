"""Plant controlled differences in independently captured work records."""

from __future__ import annotations

import pytest

from benchmarks.diagnostics.recording import Attempt, Conditions, Specification, Work
from tests.support.diagnostic import PIN, plan

OTHER = "2" * 64
SELECTION = Specification(stage="selection", instructions=PIN, response_schema=PIN, groups=(PIN,))
DRAFT = SELECTION.model_copy(update={"stage": "draft"})
EXPECTED = Conditions(
    profile=plan().profiles[0],
    evidence=PIN,
    questions=PIN,
    schema_meaning=PIN,
    retrieval=PIN,
    order=1,
    work="cold",
)


def _work() -> Work:
    selection = Attempt(
        sequence=1,
        request_id="plan",
        sdk_attempt=1,
        request_bytes="request1",
        spec=SELECTION,
        stage="selection",
        elapsed_ns=1,
        status="returned",
        raw="raw",
        model="model/a",
        provider_receipt="one",
        input_tokens=80000,
        output_tokens=0,
    )
    draft = selection.model_copy(
        update={
            "sequence": 2,
            "spec": DRAFT,
            "stage": "draft",
            "request_id": "draft",
            "provider_receipt": "two",
            "request_bytes": "request2",
            "input_tokens": 18304,
        }
    )
    return Work(
        arm="open",
        conditions=EXPECTED,
        attempts=(selection, draft),
        transport_identities=(selection.identity, draft.identity),
        cost_micro_usd=0,
        context_tokens=32768,
        elapsed_ns=600_000_000_000,
        terminal="complete",
        reason="observed",
    )


def _audit(work: Work) -> tuple[str, ...]:
    return work.audit(expected=EXPECTED, stages=(SELECTION, DRAFT), extraction_only=True)


@pytest.mark.parametrize(
    "field", ["evidence", "questions", "schema_meaning", "retrieval", "order", "work"]
)
def test_input_order_or_cold_work_mismatch(field: str) -> None:
    work = _work()
    assert not _audit(work)
    value = {"order": 2, "work": "reused"}.get(field, OTHER)
    changed = work.model_copy(update={"conditions": EXPECTED.model_copy(update={field: value})})
    assert _audit(changed) == ("unmatched conditions",)
    if field == "retrieval":
        assert not changed.audit(
            expected=EXPECTED, stages=(SELECTION, DRAFT), extraction_only=False
        )


@pytest.mark.parametrize("field", ["model", "endpoint", "name", "decoding", "cost_basis"])
def test_profile_mismatch(field: str) -> None:
    profile = EXPECTED.profile.model_copy(update={field: "different"})
    assert _audit(
        _work().model_copy(update={"conditions": EXPECTED.model_copy(update={"profile": profile})})
    ) == ("unmatched conditions",)


@pytest.mark.parametrize(
    "field",
    [
        "context_tokens",
        "input_bytes",
        "output_bytes",
        "input_tokens",
        "output_tokens",
        "deadline_s",
        "calls",
        "spend_micro_usd",
    ],
)
def test_unequal_limits(field: str) -> None:
    profile = EXPECTED.profile
    changed = profile.model_copy(update={"limits": profile.limits.model_copy(update={field: 1})})
    assert _audit(
        _work().model_copy(update={"conditions": EXPECTED.model_copy(update={"profile": changed})})
    ) == ("unmatched conditions",)


def test_independent_attempts_cost_window_and_selection_charge() -> None:
    work = _work()
    assert _audit(work.model_copy(update={"cost_micro_usd": None})) == ("unknown cost",)
    assert _audit(work.model_copy(update={"transport_identities": None})) == (
        "unreconciled transport",
    )
    assert _audit(work.model_copy(update={"context_tokens": 32769})) == ("ineligible window",)
    selection, draft = work.attempts
    extra = selection.model_copy(update={"input_tokens": 80001})
    assert _audit(work.model_copy(update={"attempts": (extra, draft)})) == (
        "exceeded input tokens",
    )
    assert "unreconciled transport" in _audit(
        work.model_copy(update={"attempts": (selection, draft, draft)})
    )
    for edit in ({"instructions": OTHER}, {"response_schema": OTHER}, {"groups": (OTHER,)}):
        altered = draft.model_copy(update={"spec": DRAFT.model_copy(update=edit)})
        assert "changed request or model" in _audit(
            work.model_copy(update={"attempts": (selection, altered)})
        )
