"""Plant controlled differences in independently captured work records."""

from __future__ import annotations

import json

import pytest

from benchmarks.diagnostics.recording import (
    Attempt,
    Conditions,
    Specification,
    Work,
    request_digest,
)
from benchmarks.diagnostics.trace import fingerprint
from tests.support.diagnostic import PIN, plan, request_payload

OTHER = "2" * 64
SELECTION = Specification.from_payload(request_payload("selection"))
DRAFT = Specification.from_payload(request_payload("draft"))
EXPECTED = Conditions(
    profile=plan().profiles[0],
    evidence=PIN,
    questions=PIN,
    schema_meaning=PIN,
    retrieval=PIN,
    order=1,
    work="cold",
)


@pytest.mark.parametrize("static", [True, False])
def test_request_preserves_distinct_listing_versions(*, static: bool) -> None:
    """A missing listing pin has the same meaning as the SDK's omitted null field."""

    def digest(origin: dict[str, str | None]) -> str:
        source = {"origin": origin}
        citation = {"source": source, "processing": {"source": source}}
        payload = json.dumps({"inputs": [{"evidence": [citation]}]})
        return request_digest(payload, static=static)

    absent = digest({})
    first = digest({"listing_version": "v1"})
    second = digest({"listing_version": "v2"})
    assert digest({"listing_version": None}) == absent
    assert first != second
    assert absent not in (first, second)


def _work() -> Work:
    selection = Attempt(
        sequence=1,
        request_id="selection",
        sdk_attempt=1,
        request_bytes=request_payload("selection"),
        spec=SELECTION,
        stage="selection",
        elapsed_ns=1,
        status="returned",
        raw="{}",
        model="model/a",
        endpoint_digest=fingerprint(EXPECTED.profile.endpoint.encode()),
        provider_receipt="one",
        input_tokens=16384,
        output_tokens=0,
    )
    draft = selection.model_copy(
        update={
            "sequence": 2,
            "spec": DRAFT,
            "stage": "draft",
            "request_id": "draft",
            "provider_receipt": "two",
            "request_bytes": request_payload("draft"),
            "input_tokens": 16384,
        }
    )
    return Work(
        arm="open",
        conditions=EXPECTED,
        attempts=(selection, draft),
        transport_identities=(selection.identity, draft.identity),
        transport_endpoints=(fingerprint(EXPECTED.profile.endpoint.encode()),) * 2,
        effective_output_limits=(8192, 8192),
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
        "per_send_input",
        "per_send_output",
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
    extra = selection.model_copy(update={"input_tokens": 16385})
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


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("request_id", "different"),
        ("model", None),
        ("sequence", 14),
        ("sdk_attempt", 2),
        ("raw", None),
        ("stage", "targeted"),
        ("elapsed_ns", 700_000_000_000),
    ],
)
def test_changed_attempt_with_a_matching_transport_copy(
    field: str, value: str | int | None
) -> None:
    work = _work()
    first, second = work.attempts
    changed = second.model_copy(update={field: value})
    assert _audit(
        work.model_copy(
            update={
                "attempts": (first, changed),
                "transport_identities": (first.identity, changed.identity),
            }
        )
    )


@pytest.mark.parametrize(
    "old", ["keep charges distinct", "check charges", "estimated charge", "draft", "{}"]
)
def test_verify_effective_bytes_without_trusting_recorded_spec(old: str) -> None:
    work = _work()
    first, second = work.attempts
    changed = second.model_copy(
        update={"request_bytes": second.request_bytes.replace(old, "altered")}
    )
    mismatch = work.model_copy(
        update={
            "attempts": (first, changed),
            "transport_identities": (first.identity, changed.identity),
        }
    )
    assert "changed request or model" in _audit(mismatch)


def test_a_small_return_does_not_prove_matching_provider_limits() -> None:
    work = _work()
    for effective in (None, (8192,), (8192, 65536), (8192, 4096)):
        assert "unverified or conflicting per-send allowance" in _audit(
            work.model_copy(update={"effective_output_limits": effective})
        )


def test_truncated_last_pass_has_no_completed_assignment() -> None:
    original = _work()
    first, second = original.attempts
    for status in ("truncated", "failed"):
        last = second.model_copy(update={"status": status, "raw": "{"})
        assert _audit(original.model_copy(update={"attempts": (first, last)}))


@pytest.mark.parametrize("position", [0, 1])
@pytest.mark.parametrize("status", ["returned", "truncated"])
def test_any_reported_endpoint_conflict_invalidates_matching_profile_metadata(
    position: int, status: str
) -> None:
    work = _work()
    for endpoint, expected in (
        (fingerprint(b"other route"), "different provider endpoint"),
        (None, "unreported provider endpoint"),
    ):
        calls = list(work.attempts)
        calls[position] = calls[position].model_copy(
            update={"endpoint_digest": endpoint, "status": status}
        )
        assert expected in _audit(work.model_copy(update={"attempts": tuple(calls)}))


def test_independent_route_evidence_must_cover_every_attempt() -> None:
    work = _work()
    expected = fingerprint(EXPECTED.profile.endpoint.encode())
    for observed in (None, (), (expected,), (expected, OTHER)):
        changed = work.model_copy(update={"transport_endpoints": observed})
        assert "unreconciled transport endpoint" in _audit(changed)


@pytest.mark.parametrize("reason", ["inference error", "retryable denial", "resource limit"])
def test_a_failure_without_a_return_cannot_also_claim_a_provider_reply(reason: str) -> None:
    _, draft = _work().attempts
    recorded = draft.model_copy(
        update={
            "status": reason,
            "raw": None,
            "model": None,
            "endpoint_digest": None,
            "provider_receipt": None,
            "input_tokens": None,
            "output_tokens": None,
        }
    )
    assert recorded.consistent(position=2, expected_model="model/a")
    for change in (
        {"raw": draft.raw},
        {"model": draft.model},
        {"provider_receipt": draft.provider_receipt},
        {"endpoint_digest": draft.endpoint_digest},
        {"input_tokens": draft.input_tokens},
        {"output_tokens": draft.output_tokens},
    ):
        altered = recorded.model_copy(update=change)
        assert not altered.consistent(position=2, expected_model="model/a")
