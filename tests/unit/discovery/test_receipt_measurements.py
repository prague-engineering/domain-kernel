"""Independent byte, time and usage boundary vectors for the receipt contracts."""

from __future__ import annotations

import secrets
from dataclasses import replace
from datetime import UTC, datetime

import pytest

import domain_kernel as dk
from domain_kernel.discovery.application.policies.attempt_policy import AttemptPolicy
from domain_kernel.discovery.application.value_objects.execution_key import ExecutionKey
from domain_kernel.discovery.infrastructure.mappers.receipt_mapper import ReceiptMapper
from domain_kernel.discovery.infrastructure.replay.journal_reply import JournalReply
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec

_LIMIT = 4


def _attempt() -> dk.DispatchAttempt:
    """Supply a small, unobserved, synthetic marker."""
    return dk.DispatchAttempt(
        id="send",
        run_id=dk.DiscoveryRunId(value="run"),
        invocation_id=dk.StrategyInvocationId(value="reader"),
        request_id="logical",
        ordinal=1,
        trigger="initial",
        predecessor_id=None,
        lease_generation="grant",
        provider_profile="carrier",
        client_request_id=None,
        transport=None,
        assembled_instructions="prompt",
        assembled_schema="schema",
        started_at=datetime(2026, 12, 1, tzinfo=UTC),
        ceiling_bytes=_LIMIT,
        replay=dk.ReplayAvailability(request="omitted", response="omitted"),
        report=dk.ProviderReport(),
    )


def test_previous_journal_read_keeps_its_canonical_bytes() -> None:
    stored = (
        b'{"record":{"fields":{"attempt_id":"send","outcome":"invalid",'
        b'"read_at":{"time":"2026-12-01T00:00:00+00:00"}},"record":"JournalRead"},"version":1}'
    )
    read = RecordCodec.decode(content=stored, expected=dk.JournalRead)
    assert read.diagnostic is None
    assert RecordCodec.encode(value=read) == stored


@pytest.mark.parametrize("size", [0, _LIMIT - 1, _LIMIT, _LIMIT + 1])
@pytest.mark.parametrize("complete", [False, True])
def test_length_never_extrapolates_unread_bytes(size: int, *, complete: bool) -> None:
    marker = _attempt()
    assert marker.size == "unknown"
    assert marker.response_bytes is None
    observed = AttemptPolicy.output(
        attempt=marker,
        body=b"x" * size,
        complete=complete,
        key=ExecutionKey(version="synthetic", secret=secrets.token_bytes(32)),
    )
    assert observed.response_bytes == size
    assert (observed.response is not None) == complete
    assert observed.size == ("exact" if complete else "at_least")
    assert observed.uncertain
    assert observed.outcome == (
        "oversize" if size > _LIMIT else "received" if complete else "possible"
    )


@pytest.mark.parametrize("value", [None, 0, 7])
@pytest.mark.parametrize("hit", [None, False, True])
def test_provider_fields_keep_their_own_absence_and_zero(
    value: int | None, *, hit: bool | None
) -> None:
    report = ReceiptMapper.report(
        credential="dummy",
        data={
            "usage": {
                "prompt_tokens": value,
                "completion_tokens": value,
                "total_tokens": value,
                "completion_tokens_details": {"reasoning_tokens": value},
                "prompt_tokens_details": {"cached_tokens": value, "cache_write_tokens": value},
                "cache_hit": hit,
            },
        },
    )
    assert report == dk.ProviderReport(
        source="provider",
        input_tokens=value,
        output_tokens=value,
        total_tokens=value,
        reasoning_tokens=value,
        cached_tokens=value,
        cache_write_tokens=value,
        cache_hit=hit,
    )
    assert report.model is None
    assert report.snapshot is None


def test_restricted_metadata_and_unusable_counts_remain_unknown() -> None:
    credential = "synthetic-only"
    assert ReceiptMapper.report(
        credential=credential,
        data={
            "model": "model/" + credential,
            "model_snapshot": "https://dummy.invalid",
            "usage": {
                "prompt_tokens": False,
                "completion_tokens": -1,
                "total_tokens": "0",
                "cache_hit": 1,
                "prompt_tokens_details": {"cached_tokens": 0.1},
            },
        },
    ) == dk.ProviderReport(source="provider")
    assert ReceiptMapper.echo(body=b'{"id":"synth\\u0065tic-only"}', credential=credential)


def test_unknown_duration_cannot_turn_into_a_timestampless_measurement() -> None:
    marker = _attempt()
    with pytest.raises(ValueError, match="interval"):
        _ = replace(marker, elapsed_seconds=0.0)
    with pytest.raises(ValueError, match="interval"):
        _ = replace(marker, started_at=marker.started_at.replace(tzinfo=None))
    with pytest.raises(ValueError, match="interval"):
        _ = replace(marker, ended_at=marker.started_at, elapsed_seconds=float("nan"))


def test_escaped_private_identifiers_cannot_reenter_through_a_coordinated_capture() -> None:
    assert ReceiptMapper.echo(body=b'{"id":"Be\\u0061rer fixture"}', credential="different")
    reply = dk.ModelResponse(output_json="{}", model_id="sk-fixture")
    payload = JournalReply.codec.dump_json(reply)
    with pytest.raises(dk.ReplayUnavailableError):
        _ = JournalReply.checked(payload=payload, coordinated=True)
    assert JournalReply.checked(payload=payload, coordinated=False) == reply
