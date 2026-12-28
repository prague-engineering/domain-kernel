"""Public data policy and side-effect-free inspection."""

import socket
import sqlite3
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

import domain_kernel as dk
from domain_kernel.discovery.infrastructure.managed_transport import Release
from domain_kernel.discovery.infrastructure.prepared_handoff import PreparedHandoff
from tests.support.inference import synthetic_access


def test_presets_separate_copy_permission_from_sensitive_payloads() -> None:
    default = dk.DataRetentionPolicy()
    strict = dk.DataRetentionPolicy.confidential()
    archive = dk.DataRetentionPolicy.archive()
    assert default.document_copies is dk.DocumentCopyPolicy.ON_REQUEST
    assert strict.document_copies is dk.DocumentCopyPolicy.PROHIBITED
    assert not strict.discovery_guidance
    assert archive.document_copies is dk.DocumentCopyPolicy.AUTOMATIC
    assert archive.extracted_text
    assert archive.evidence_excerpts
    assert all(
        not policy.model_requests and not policy.model_responses
        for policy in (default, strict, archive)
    )
    capture = strict.with_changes(model_responses=True)
    assert capture.model_responses
    assert not strict.model_responses
    assert not capture.model_requests


def test_legacy_copy_settings_and_conflicting_policy(tmp_path: Path) -> None:
    path = tmp_path / "policy.toml"
    _ = path.write_text("[retention]\noriginals = true\n")
    assert (
        dk.ClientConfiguration.from_toml(path=path).retention.document_copies
        is dk.DocumentCopyPolicy.AUTOMATIC
    )
    _ = path.write_text('[retention]\noriginals = false\ndocument_copies = "automatic"\n')
    with pytest.raises(dk.ConfigurationError):
        _ = dk.ClientConfiguration.from_toml(path=path)


def test_configuration_is_detached_and_has_distinct_clocks(tmp_path: Path) -> None:
    config = dk.ClientConfiguration(
        base_dir=tmp_path, inference=dk.InferencePolicy(timeout_seconds=950.0)
    )
    report = dk.Client(config=config).inspect_configuration()
    assert report.limits.call_timeout.effective == config.inference.timeout_seconds
    assert report.limits.consolidation_timeout.effective == config.inference.timeout_seconds
    assert report.limits["discovery.call_timeout"].effective == 10 * 60
    assert report.limits.stage_timeout.state == dk.LimitState.INAPPLICABLE
    assert report.limits.run_timeout.state == dk.LimitState.INAPPLICABLE
    assert report.inference.permitted_destinations == ()
    assert not list(tmp_path.iterdir())


def test_limits_reject_untrusted_callables_and_invalid_overrides() -> None:
    def untrusted() -> None:
        raise AssertionError

    with pytest.raises(TypeError):
        _ = dk.inspect_limits(operation=untrusted)
    with pytest.raises(ValueError, match="positive"):
        _ = dk.inspect_limits(operation=dk.Model.list_review_cases, limit=0)
    size = 25
    page = dk.inspect_limits(operation=dk.Model.list_review_cases, limit=size)
    assert page.page_size.effective == size
    assert "25" in page.page_size.explanation
    bundle = dk.inspect_limits(operation=dk.DomainModelBundle.deserialize, max_bytes=1 << 30)
    assert bundle["max_bytes"].effective == 64 * 1024 * 1024


@pytest.mark.parametrize("increment", [0, 1])
@pytest.mark.parametrize("toml", [False, True])
def test_every_numeric_client_setting_has_one_detached_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, increment: int, *, toml: bool
) -> None:
    defaults = dk.ClientConfiguration(base_dir=tmp_path)
    expected: dict[str, dict[str, int | float]] = {}
    for group, settings in (
        ("processing", defaults.processing),
        ("inference", defaults.inference),
        ("source_selection", defaults.source_selection),
    ):
        numbers: dict[str, int | float] = {}
        supplied = settings.model_dump()
        for key in type(settings).model_fields:
            value: object = supplied.get(key)
            if type(value) is int or type(value) is float:
                numbers[key] = value + increment
        expected[group] = numbers
    original = dk.Client(config=defaults).inspect_configuration()
    if toml:
        path = tmp_path / "file-marker.toml"
        _ = path.write_text(
            "\n".join(
                f"[{group}]\n" + "\n".join(f"{key} = {value}" for key, value in numbers.items())
                for group, numbers in expected.items()
            )
        )
        client = dk.Client(config=path)
        _ = path.write_text("invalid TOML that must never be reread")
    else:
        client = dk.Client(
            config=dk.ClientConfiguration.model_validate({"base_dir": tmp_path, **expected})
        )

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Inspection attempted I/O")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", refuse)
        patch.setattr(socket, "getaddrinfo", refuse)
        patch.setattr(sqlite3, "connect", refuse)
        report = client.inspect_configuration()
        assert {item.category for item in report.retention} == set(dk.DataCategory)
        assert "file-marker" not in repr(report)
        for group, numbers in expected.items():
            for field, value in numbers.items():
                key = f"{group}.{field}"
                record = report.limits[key]
                assert original.limits[key].origin is dk.LimitOrigin.DEFAULT
                assert record.origin is (dk.LimitOrigin.TOML if toml else dk.LimitOrigin.PYTHON)
                assert record.configured == value
                assert record.effective == value
                unit = (
                    "bytes"
                    if field.endswith("bytes")
                    else "seconds"
                    if field.endswith("seconds")
                    else "count"
                )
                assert record.unit == unit
                assert unit in record.explanation
                assert key in record.explanation
                assert str(value) in record.explanation
                assert record.next_action in record.explanation
    assert not (tmp_path / ".domain-kernel").exists()


def test_gateway_bound_is_distinct_from_handoff_and_run(tmp_path: Path) -> None:
    ceiling = 45.0
    gateway = dk.LangGraphDiscoveryGateway(
        directory=tmp_path / "private",
        gateway=None,
        stage_timeout_seconds=ceiling,
        profile="freight",
    )
    client = dk.Client(
        config=dk.ClientConfiguration(
            base_dir=tmp_path,
            model_gateway=gateway,
            inference=dk.InferencePolicy(timeout_seconds=ceiling),
        )
    )
    report = client.inspect_configuration()
    assert report.limits["gateway.standalone_timeout"].origin is dk.LimitOrigin.PYTHON
    assert report.limits["gateway.stage_timeout_seconds"].origin is dk.LimitOrigin.PYTHON
    assert report.limits.call_timeout.state is dk.LimitState.UPPER_BOUND
    assert report.limits.call_timeout.controlling == (
        "inference.timeout_seconds",
        "gateway.standalone_timeout",
    )
    assert report.limits["discovery.call_timeout"].effective == ceiling
    assert any(c.state is dk.LimitState.UNKNOWN for c in report.limits.call_timeout.constraints)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "url",
    [
        "http://example.test/submit",
        "https://fake-secret@provider.example/submit",
        "https://provider.test/v1?api_key=fake-secret",
        "https://provider.test//submit",
        "https://*.example/submit",
        "https://provider.test:0/v1",
        "http://localhost/v1",
        "https://provider.test/v1?version=1&version=2",
        "https://provider.test/../submit",
        "https://provider.test/v1#fake-secret",
        "https://provider.test/%2Fsubmit",
    ],
)
def test_ambiguous_or_insecure_urls_are_refused_without_secret_echo(url: str) -> None:
    with pytest.raises(ValidationError) as caught:
        _ = dk.InferenceDestination(url=url, deployment="depot")
    assert "fake-secret" not in str(caught.value)


@given(
    port=st.integers(min_value=1, max_value=65535),
    suffix=st.text(alphabet="abxyz123", min_size=1, max_size=10),
)
def test_exact_destination_has_no_implicit_aliases(port: int, suffix: str) -> None:
    target = dk.InferenceDestination(
        url=f"https://depot.example:{port}/path?version=1", deployment="A"
    )
    access = dk.InferenceAccess(policy=dk.InferencePolicy(authorized_remote_destinations=(target,)))
    access.check_target(
        destination=dk.InferenceDestination(
            url=target.url.replace("depot", "DEPOT"), deployment="A"
        )
    )
    for changed in (
        dk.InferenceDestination(url=target.url, deployment="A" + suffix),
        dk.InferenceDestination(url=target.url.replace("path", "path" + suffix), deployment="A"),
        dk.InferenceDestination(url=target.url + suffix, deployment="A"),
        dk.InferenceDestination(url=target.url.replace("depot", "depot" + suffix), deployment="A"),
        dk.InferenceDestination(
            url=target.url.replace(f":{port}/", f":{port % 65535 + 1}/"), deployment="A"
        ),
    ):
        with pytest.raises(dk.DispatchDeniedError):
            access.check_target(destination=changed)
    with pytest.raises(dk.DispatchDeniedError):
        access.authorize(destination=target, content=b"no content rights")


@pytest.mark.asyncio
async def test_last_handoff_refuses_mismatched_peers_targets_and_payloads() -> None:
    destination = dk.InferenceDestination(url="http://127.0.0.1:8080/send", deployment="depot")
    body = b'{"notice":"approved"}'
    handoff = PreparedHandoff(destination=destination, content=body)
    handoff.verify(url=destination.url, content=body)
    for url, content in (
        (destination.url + "/other", body),
        (destination.url, b'{"notice":"changed"}'),
        (destination.url, b'{"notice":"changed","notice":"approved"}'),
        (destination.url, b"unverifiable"),
    ):
        with pytest.raises(dk.DispatchDeniedError):
            handoff.verify(url=url, content=content)

    class WrongPeer:
        def get_extra_info(self, info: str) -> object:
            assert info == "server_addr"
            return ("192.0.2.1", 8080)

    release = Release(handoff=handoff, access=synthetic_access(destination=destination))
    with pytest.raises(dk.DispatchDeniedError, match="connected peer"):
        await release.trace("connection.connect_tcp.complete", {"return_value": WrongPeer()})
    with pytest.raises(dk.DispatchDeniedError):
        await release.trace("http11.send_request_headers.started", {})
    assert not release.released


def test_injected_parser_requirements_are_captured_without_asset_access(tmp_path: Path) -> None:
    parser = dk.DoclingParser.for_discovery(tokenizer_path=tmp_path / "private-marker")
    report = dk.Client(
        config=dk.ClientConfiguration(base_dir=tmp_path),
        integrations=dk.ClientIntegrations(format_parsers={"pdf": parser}),
    ).inspect_configuration()
    assert report.local_processing.required_assets == ("Docling", "o200k_base tokenizer")
    assert "private-marker" not in repr(report)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    ("path", "amount", "unit"),
    [
        ("timeout_seconds", 60, "seconds"),
        ("max_memory_bytes", 512 << 20, "bytes"),
        ("max_input_bytes", 64 << 20, "bytes"),
        ("max_documents", 256, "count"),
        ("max_expanded_statements", 1_000_000, "count"),
        ("max_returned_statements", 1_000_000, "count"),
        ("max_output_bytes", 16 << 20, "bytes"),
    ],
)
def test_synthetic_worker_profile_cannot_hide_a_host_ceiling(
    path: str, amount: int, unit: str
) -> None:
    """Exercise the report policy only. The optional worker belongs to issue 123."""

    def policy(sdk: int | None, host: dk.LimitConstraint) -> dk.LimitRecord:
        return dk.LimitRecord(
            operation="synthetic",
            path=path,
            unit=unit,
            configured=sdk,
            origin=dk.LimitOrigin.PYTHON,
            constraints=(
                dk.LimitConstraint(
                    path=path,
                    value=sdk,
                    state=dk.LimitState.DISABLED if sdk is None else dk.LimitState.KNOWN,
                ),
                host,
            ),
        )

    unknown = dk.LimitConstraint(path="host", value=None, state=dk.LimitState.UNKNOWN)
    tighter = dk.LimitConstraint(path="host", value=amount - 1)
    assert policy(amount, unknown).state is dk.LimitState.UPPER_BOUND
    assert policy(None, unknown).state is dk.LimitState.UNKNOWN
    for value in (amount, None):
        effective = policy(value, tighter)
        assert effective.controlling == ("host",)
        assert effective.effective == amount - 1
        assert str(amount - 1) in effective.explanation
    disabled = dk.LimitConstraint(path="host", value=None, state=dk.LimitState.DISABLED)
    assert policy(None, disabled).state is dk.LimitState.DISABLED
    assert policy(amount, disabled).effective == amount


def test_bound_gateways_distinguish_omitted_limits_from_explicit_defaults(tmp_path: Path) -> None:
    routed = dk.DiscoveryStageRoute(
        profile="verify", gateway=dk.LiteLLMGateway(api_key="fixture", max_output_tokens=2048)
    )
    implicit = dk.LangGraphDiscoveryGateway(
        stage_routes={dk.DiscoveryStage.VERIFY: routed},
        directory=tmp_path,
        profile="freight",
        gateway=dk.LocalReplayGateway(
            path=tmp_path / "replay",
            profile="local",
            gateway=dk.LiteLLMGateway(api_key="fixture"),
        ),
    )
    explicit = dk.LangGraphDiscoveryGateway(
        stage_routes={dk.DiscoveryStage.VERIFY: routed},
        directory=tmp_path,
        profile="freight",
        gateway=dk.LocalReplayGateway(
            path=tmp_path / "replay",
            profile="local",
            gateway=dk.LiteLLMGateway(api_key="fixture", max_output_tokens=2048),
            max_attempts=1,
        ),
        batch_bytes=48_000,
        concurrency=3,
        max_request_bytes=512_000,
        stage_timeout_seconds=None,
        stage_max_attempts=None,
        endpoint_concurrency=1,
    )

    def inspect(gateway: dk.LangGraphDiscoveryGateway) -> dk.LimitReport:
        config = dk.ClientConfiguration(base_dir=tmp_path, model_gateway=gateway)
        return dk.Client(config=config).inspect_configuration().limits

    defaults, supplied = inspect(implicit), inspect(explicit)
    for name in (
        "batch_bytes",
        "concurrency",
        "max_request_bytes",
        "endpoint_concurrency",
        "stage_timeout_seconds",
        "stage_max_attempts",
        "default.max_attempts",
        "default.default.max_output_tokens",
    ):
        key = f"gateway.{name}"
        assert defaults[key].configured == supplied[key].configured
        assert defaults[key].origin is dk.LimitOrigin.DEFAULT
        assert supplied[key].origin is dk.LimitOrigin.PYTHON
        assert "(default," in defaults[key].explanation
        assert "(python," in supplied[key].explanation
    assert defaults["gateway.verify.max_output_tokens"].origin is dk.LimitOrigin.PYTHON
    assert supplied["gateway.stage_timeout_seconds"].state is dk.LimitState.DISABLED
    assert defaults["gateway.standalone_timeout"].origin is dk.LimitOrigin.DEFAULT
    assert supplied["gateway.standalone_timeout"].origin is dk.LimitOrigin.DEFAULT
    assert implicit.discovery_profile == explicit.discovery_profile
    assert not list(tmp_path.iterdir())
