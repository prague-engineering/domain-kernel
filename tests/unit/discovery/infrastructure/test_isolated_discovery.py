from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import domain_kernel as dk
from domain_kernel.discovery.infrastructure.langgraph.execution_state import ExecutionState
from examples.recover_discovery import OfflineRecovery
from tests.support.discovery.make_request import make_request


@given(
    stages=st.sets(st.sampled_from(tuple(dk.DiscoveryStage))),
    labels=st.lists(st.sampled_from(["artifact", "role", "work"]), min_size=1, max_size=5),
    mode=st.sampled_from([True, False, None]),
    connected=st.sets(st.sampled_from(tuple(dk.DiscoveryStage))),
    primary=st.booleans(),
)
def test_recovery_copy_preserves_profiles_and_label_order(
    *,
    stages: set[dk.DiscoveryStage],
    labels: list[str],
    mode: bool | None,
    connected: set[dk.DiscoveryStage],
    primary: bool,
) -> None:
    provider = dk.LangGraphDiscoveryGateway(
        retain_responses=True, gateway=None, profile="provider", directory=Path("provider")
    )
    detector = dk.NamedEntityHints(
        predict=lambda _text, _labels: [], labels=labels, profile="hints"
    )
    source = dk.LangGraphDiscoveryGateway(
        retain_responses=True,
        gateway=provider if primary else None,
        profile="model",
        directory=Path("original"),
        mention_detector=detector,
        decisions_enabled=mode,
        stage_routes={
            stage: dk.DiscoveryStageRoute(
                gateway=provider if stage in connected else None, profile=stage.value
            )
            for stage in stages
        },
    )
    copy = OfflineRecovery.isolate(gateway=source, directory=Path("copy"))
    assert copy.gateway is None
    assert copy.decisions_active == source.decisions_active
    assert copy.decisions_enabled is source.decisions_active
    assert copy.decision_provider() is None
    assert copy.profile == source.profile
    assert copy.stage_routes.keys() == stages
    assert all(r.gateway is None and r.profile == s.value for s, r in copy.stage_routes.items())
    assert copy.mention_detector is not None
    assert copy.mention_detector.predict is not detector.predict
    assert copy.mention_detector.profile == detector.profile
    assert tuple(copy.mention_detector.labels) == tuple(labels)
    assert source.mention_detector is detector
    assert source.gateway is (provider if primary else None)
    assert all(
        r.gateway is (provider if stage in connected else None)
        for stage, r in source.stage_routes.items()
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "hazard", ["original", "link", "stages", "stage-routes", "endpoint-decisions"]
)
async def test_refuse_unsafe_recovery_directory(tmp_path: Path, hazard: str) -> None:
    original = tmp_path / "source"
    original.mkdir()
    client = dk.LangGraphDiscoveryGateway(
        retain_responses=True, directory=original, profile="primary", gateway=None
    )
    copy = original if hazard == "original" else tmp_path / "copy"
    if hazard == "link":
        copy.symlink_to(original, target_is_directory=True)
    elif hazard != "original":
        copy.mkdir()
        _ = (copy / f"{hazard}.sqlite3").write_bytes(b"untouched")
    before = {p: p.read_bytes() for p in copy.iterdir()}
    request = make_request(name="policy", text="A request", scope="delivery", arm="copy")
    with pytest.raises(dk.InferenceError, match=r"private checkpoint copy.*journals"):
        _ = await OfflineRecovery.recover(gateway=client, directory=copy, request=request)
    assert {p: p.read_bytes() for p in copy.iterdir()} == before


def test_checkpoint_binds_effective_execution_settings() -> None:
    request = make_request(name="delivery", text="A delivery", scope="delivery", arm="copy")
    source = dk.LangGraphDiscoveryGateway(
        retain_responses=True, profile="source", gateway=None, directory=Path("data")
    )
    expected = ExecutionState(config=source, request=request).checkpoint_key
    for changed in (
        replace(source, stage_timeout_seconds=10.0),
        replace(source, stage_max_attempts=2),
        replace(source, concurrency=2),
        replace(source, endpoint_concurrency=2),
        replace(source, proposal_batching=True),
        replace(source, scope_shadow=True),
    ):
        assert ExecutionState(config=changed, request=request).checkpoint_key != expected


# Full schema generation under coverage varies with process load. This is an
# identity assertion, so retain every generated example without a time budget.
@settings(deadline=None)
@given(
    tokens=st.integers(min_value=1, max_value=100000),
    alias=st.text(alphabet="abcde", min_size=1, max_size=8),
    table=st.booleans(),
    stage=st.sampled_from(tuple(dk.DiscoveryStage)),
)
def test_generated_semantic_changes_separate_checkpoint_keys(
    tokens: int, alias: str, stage: dk.DiscoveryStage, *, table: bool
) -> None:
    base = make_request(name="delivery", text="A delivery", scope="delivery", arm="copy")
    request = replace(
        base,
        max_output_tokens=tokens,
        approved_concept_aliases=(("role", (alias,)),),
        inputs=(replace(base.inputs[0], is_table=table),),
    )
    original = dk.LangGraphDiscoveryGateway(
        retain_responses=True,
        profile="source",
        gateway=None,
        directory=Path("original"),
        stage_routes={stage: dk.DiscoveryStageRoute(profile="fixture", gateway=None)},
    )
    isolated = OfflineRecovery.isolate(gateway=original, directory=Path("copy"))
    expected = ExecutionState(config=original, request=request).checkpoint_key
    assert ExecutionState(config=isolated, request=request).checkpoint_key == expected
    for changed in (
        replace(request, inputs=(replace(request.inputs[0], is_table=not table),)),
        replace(request, max_output_tokens=tokens + 1),
        replace(request, approved_concept_aliases=(("role", (alias + "x",)),)),
    ):
        assert ExecutionState(config=isolated, request=changed).checkpoint_key != expected
    altered = replace(
        isolated, stage_routes={stage: dk.DiscoveryStageRoute(profile="changed", gateway=None)}
    )
    assert ExecutionState(config=altered, request=request).checkpoint_key != expected
