"""Check the exact public recovery example with journal-free, disposable copies."""

from __future__ import annotations

import json
import shutil
from dataclasses import replace
from hashlib import sha256
from typing import TYPE_CHECKING, override

import pytest
from pydantic import TypeAdapter

import domain_kernel as dk
from domain_kernel.discovery.infrastructure.checkpoint.stage_checkpoints import StageCheckpoints
from examples import recover_discovery
from examples.recover_discovery import OfflineRecovery
from tests.support.discovery.delivery import POLICY, REVISED, Script, delivery, write_policy
from tests.support.discovery.lookup import capture_lookup, lookup_fixture, lookup_request
from tests.support.discovery.make_request import make_request
from tests.support.discovery.offline import (
    NO_MATCH,
    copy_checkpoints,
    fresh,
    observe,
    restored,
    snapshot,
)
from tests.support.discovery.replay import Replay
from tests.support.inference import fixture_gateway

if TYPE_CHECKING:
    from pathlib import Path

    from domain_kernel.discovery.infrastructure.checkpoint.checkpoint import Checkpoint
    from tests.support.discovery.observations import Observations

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.mark.parametrize("lookup", [True, False], ids=["lookup", "delivery"])
async def test_completed_in_fresh_processes(
    tmp_path: Path, record_observation: Observations, *, lookup: bool
) -> None:
    directory = tmp_path / "capture"
    if lookup:
        request, expected = await capture_lookup(directory)
        profile = "discovery-standards-v1"
    else:
        script = Script()
        profile = "delivery"
        gateway = dk.LangGraphDiscoveryGateway(
            retain_responses=True,
            directory=directory,
            profile=profile,
            gateway=fixture_gateway(script),
            evidence_bound=False,
        )
        request, expected = await delivery(workspace=tmp_path, gateway=gateway)
        assert script.attempts == ["extract", "coverage", "verify"]
    case = Replay.capture(request=request, expected=expected, profile=profile)
    for mode in ("offline", "connected"):
        fresh(record=record_observation, folder=tmp_path, source=directory, case=case, mode=mode)
        record_observation(mode)


_INVALID_STAGES: dict[str, object] = {
    "invalid-null": None,
    "invalid-false": False,
    "invalid-number": 0,
    "invalid-list": [],
}


@pytest.mark.parametrize(
    ("mutation", "reason", "action"),
    [
        ("stage", "stage missing", "restore a complete supported checkpoint"),
        ("unknown", "unsupported stage", "compatible reader or checkpoint"),
        *(
            (name, "unsupported stage", "compatible reader or checkpoint")
            for name in _INVALID_STAGES
        ),
        ("unbound", "identity mismatch", "restore the matching checkpoint"),
        ("corrupt", "integrity", "restore the verified bytes"),
        ("pointer", "damaged checkpoint pointer", "restore the verified pointer"),
        ("missing", "object is missing", "restore the exact referenced object"),
        ("text", *NO_MATCH),
    ],
    ids=(
        "stage",
        "unknown",
        *_INVALID_STAGES,
        "unbound",
        "corrupt",
        "pointer",
        "missing",
        "text",
    ),
)
async def test_lookup_refusal_and_restoration(
    tmp_path: Path, record_observation: Observations, mutation: str, reason: str, action: str
) -> None:
    original = tmp_path / "original"
    request, expected = await capture_lookup(original)
    recorder = Script(stop=True)
    gateway = dk.LangGraphDiscoveryGateway(
        retain_responses=True,
        directory=original,
        profile="discovery-standards-v1",
        gateway=fixture_gateway(recorder),
        evidence_bound=False,
    )
    directory = copy_checkpoints(original=original, directory=tmp_path / "isolated")
    await observe(
        record=record_observation,
        gateway=gateway,
        directory=directory,
        request=request,
        expected=expected,
    )
    (pointer,) = [p for p in (directory / "checkpoints").iterdir() if p.is_file()]
    obj = pointer.parent / "objects" / pointer.read_text()
    changed = request
    match mutation:
        case "unbound":
            fixture = lookup_fixture()
            _ = (obj.parent / fixture.checkpoint_digest).write_text(fixture.checkpoint_json)
            _ = pointer.write_text(fixture.checkpoint_digest)
        case name if name in _INVALID_STAGES or name in {"stage", "unknown"}:
            payload: dict[str, object] = TypeAdapter(dict[str, object]).validate_json(
                obj.read_bytes()
            )
            if mutation == "stage":
                del payload["stage"]
            elif mutation in _INVALID_STAGES:
                payload["stage"] = _INVALID_STAGES[mutation]
            else:
                payload["stage"] = "future"
            content = json.dumps(payload).encode()
            digest = sha256(content).hexdigest()
            _ = (obj.parent / digest).write_bytes(content)
            _ = pointer.write_text(digest)
        case "corrupt":
            _ = obj.write_bytes(b"damaged")
        case "pointer":
            _ = pointer.write_bytes(b"\xff")
        case "missing":
            obj.unlink()
        case "text":
            changed = lookup_request(text="A new lookup source.")
        case _:
            raise AssertionError(mutation)
    await observe(
        record=record_observation,
        gateway=gateway,
        directory=directory,
        request=changed,
        expected=(reason, action),
    )
    assert mutation != "missing" or not obj.exists()
    shutil.rmtree(directory / "checkpoints")
    _ = copy_checkpoints(original=original, directory=directory)
    await observe(
        record=record_observation,
        gateway=gateway,
        directory=directory,
        request=request,
        expected=expected,
    )
    restored(
        source=directory,
        request=request,
        expected=expected,
        gateway=gateway,
        record=record_observation,
    )
    assert recorder.attempts == []


@pytest.mark.parametrize(
    "field", ["table", "aliases", "tokens", "provider", "pins", "pending", "bytes"]
)
async def test_request_identity(
    tmp_path: Path, record_observation: Observations, field: str
) -> None:
    original = tmp_path / "source"
    request, expected = await capture_lookup(original)
    recorder = Script(stop=True)
    gateway = dk.LangGraphDiscoveryGateway(
        retain_responses=True,
        directory=original,
        profile="discovery-standards-v1",
        gateway=fixture_gateway(recorder),
        evidence_bound=False,
    )
    copy = copy_checkpoints(original=original, directory=tmp_path / "isolated")
    changes = {
        "table": replace(request, inputs=(replace(request.inputs[0], is_table=True),)),
        "aliases": replace(request, approved_concept_aliases=(("lookup", ("code",)),)),
        "tokens": replace(request, max_output_tokens=1),
        "provider": replace(request, use_provider_output_limit=True),
        "pins": replace(request, approved_concept_pins=(("lookup", "k1", 1),)),
        "pending": replace(request, discovery_pending_concepts=(("lookup", "k1", "Lookup."),)),
        "bytes": replace(request, discovery_output_bytes=1),
    }
    await observe(
        record=record_observation,
        gateway=gateway,
        directory=copy,
        request=request,
        expected=expected,
    )
    await observe(
        record=record_observation,
        gateway=gateway,
        directory=copy,
        request=changes[field],
        expected=NO_MATCH,
    )
    await observe(
        record=record_observation,
        gateway=gateway,
        directory=copy,
        request=request,
        expected=expected,
    )
    restored(
        source=copy, request=request, expected=expected, gateway=gateway, record=record_observation
    )
    assert not recorder.attempts


class _TableAware(Script):
    @override
    async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
        if request.inputs[0].is_table and request.provider_stage == "extract":
            self.attempts.append("extract")
            return dk.ModelResponse(model_id="local/delivery", output_json='{"claims":[]}')
        return await super().generate(request=request)


async def test_journal_and_transposed_pointer(
    tmp_path: Path, record_observation: Observations
) -> None:
    script = _TableAware()
    gateway = dk.LangGraphDiscoveryGateway(
        retain_responses=True,
        directory=tmp_path / "source",
        profile="policy",
        gateway=fixture_gateway(script),
        evidence_bound=False,
    )
    request = make_request(name="delivery", text=POLICY, scope="Delivery operations", arm="journal")
    saved = await gateway.generate(request=request)
    assert "delivery-time" in saved.output_json
    store = gateway.directory / "checkpoints"
    (first,) = [p for p in store.iterdir() if p.is_file()]
    table = replace(request, inputs=(replace(request.inputs[0], is_table=True),))
    baseline = _TableAware()
    clean = replace(gateway, gateway=fixture_gateway(baseline), directory=tmp_path / "clean")
    empty = await clean.generate(request=table)
    assert empty != saved
    assert "delivery-time" not in empty.output_json
    assert baseline.attempts == ["extract", "coverage"]
    assert await gateway.generate(request=table) == empty
    assert script.attempts == ["extract", "coverage", "verify", *baseline.attempts]
    # Remove checkpoints from a separate copy to exercise the journal hit alone.
    journal = tmp_path / "journal"
    journal.mkdir(mode=0o700)
    _ = shutil.copy(gateway.directory / "stages.sqlite3", journal / "stages.sqlite3")
    script.stop = True
    assert await replace(gateway, directory=journal).generate(request=table) == empty
    assert script.attempts == ["extract", "coverage", "verify", *baseline.attempts]
    record_observation.measure("journal", shared=script.attempts, clean=baseline.attempts)

    directory = copy_checkpoints(original=gateway.directory, directory=tmp_path / "private")
    (other,) = [p for p in store.iterdir() if p.is_file() and p != first]
    pointer = directory / "checkpoints" / other.name
    for replacement, expected in (
        (other, empty),
        (first, ("identity mismatch", "restore the matching checkpoint")),
        (other, empty),
    ):
        _ = pointer.write_bytes(replacement.read_bytes())
        await observe(
            gateway=gateway,
            directory=directory,
            request=table,
            record=record_observation,
            expected=expected,
        )
    restored(
        source=directory, request=table, expected=empty, gateway=gateway, record=record_observation
    )


def _invoicing(request: dk.ModelRequest) -> dk.ModelRequest:
    assert request.context_json is not None
    changed = request.context_json.replace("Delivery operations", "Invoicing")
    assert changed != request.context_json
    return replace(request, context_json=changed)


@pytest.mark.parametrize("field", ["document", "context", "profile", "limit"])
async def test_changed_request(
    tmp_path: Path, record_observation: Observations, field: str
) -> None:
    script = Script()
    gateway = dk.LangGraphDiscoveryGateway(
        retain_responses=True,
        directory=tmp_path / "source",
        profile="policy",
        gateway=fixture_gateway(script),
        evidence_bound=False,
    )
    request, expected = await delivery(workspace=tmp_path, gateway=gateway)
    script.stop = True
    before = script.attempts.copy()
    copy = copy_checkpoints(original=gateway.directory, directory=tmp_path / "isolated")
    await observe(
        record=record_observation,
        gateway=gateway,
        directory=copy,
        request=request,
        expected=expected,
    )
    changed = request
    config = gateway
    if field == "document":
        write_policy(path=tmp_path / "inputs/revised.docx", text=REVISED)
        from domain_kernel.configuration import DoclingParser, FilesystemReader, Parsers  # noqa: PLC0415 - optional document case

        settings = dk.ClientConfiguration(
            base_dir=tmp_path,
            readers=[FilesystemReader(name="inputs", root="inputs")],
            parsers=Parsers(documents=DoclingParser()),
        )
        project = await dk.Client(actor="depot", config=settings).get_project(name="delivery")
        source = await project.ingest_source(name="revised", source=dk.Word(path="revised.docx"))
        passages: list[dk.InferenceInput] = []
        for citation in source.evidence:
            paragraph = (await project.get_evidence(evidence=citation)).excerpt
            assert paragraph == REVISED
            passages.append(dk.InferenceInput(text=paragraph, evidence=(citation,)))
        changed = replace(request, inputs=tuple(passages))
    elif field == "context":
        changed = _invoicing(request)
    elif field == "limit":
        assert request.discovery_output_bytes == 128 * 1024
        changed = replace(request, discovery_output_bytes=None)
    else:
        config = replace(gateway, profile="new")
    await observe(
        record=record_observation,
        gateway=config,
        directory=copy,
        request=changed,
        expected=NO_MATCH,
    )
    await observe(
        record=record_observation,
        gateway=gateway,
        directory=copy,
        request=request,
        expected=expected,
    )
    restored(
        source=copy, request=request, expected=expected, gateway=gateway, record=record_observation
    )
    assert script.attempts == before


@pytest.mark.parametrize("multiple", [False, True], ids=["stage-only", "primary-and-two"])
async def test_routing(tmp_path: Path, record_observation: Observations, *, multiple: bool) -> None:
    main, extract, verify = Script(), Script(), Script()
    routes = {
        dk.DiscoveryStage.EXTRACT: dk.DiscoveryStageRoute(
            profile="paragraph", gateway=fixture_gateway(extract)
        )
    }
    if multiple:
        routes[dk.DiscoveryStage.VERIFY] = dk.DiscoveryStageRoute(
            profile="review", gateway=fixture_gateway(verify)
        )
    source = dk.LangGraphDiscoveryGateway(
        retain_responses=True,
        directory=tmp_path / "source",
        profile="main",
        gateway=fixture_gateway(main),
        evidence_bound=False,
        stage_routes=routes,
    )
    request, expected = await delivery(workspace=tmp_path, gateway=source)
    assert extract.attempts == ["extract"]
    assert main.attempts == (["coverage"] if multiple else ["coverage", "verify"])
    assert verify.attempts == (["verify"] if multiple else [])
    record_observation.measure(
        "routes", primary=main.attempts, extract=extract.attempts, verify=verify.attempts
    )
    record_observation("capture")
    for script in (main, extract, verify):
        script.stop = True
        script.attempts.clear()
    gateway = source if multiple else replace(source, gateway=None)
    changed = _invoicing(request)
    altered = replace(
        gateway,
        stage_routes={
            **routes,
            dk.DiscoveryStage.EXTRACT: replace(
                routes[dk.DiscoveryStage.EXTRACT], profile="different"
            ),
        },
    )
    for name, config, req, result in (
        ("context", gateway, changed, NO_MATCH),
        ("match", gateway, request, expected),
        ("profile", altered, request, NO_MATCH),
    ):
        copy = copy_checkpoints(original=source.directory, directory=tmp_path / name)
        await observe(
            record=record_observation, gateway=config, directory=copy, request=req, expected=result
        )
        assert not main.attempts
        assert not extract.attempts
        assert not verify.attempts
        record_observation.measure(
            name, primary=main.attempts, extract=extract.attempts, verify=verify.attempts
        )
        record_observation(name)
    restored(
        source=source.directory,
        request=request,
        expected=expected,
        gateway=gateway,
        record=record_observation,
    )
    assert all(gateway.stage_routes[s].gateway is route.gateway for s, route in routes.items())
    if not multiple:
        ordinary = copy_checkpoints(original=source.directory, directory=tmp_path / "ordinary")
        with pytest.raises(dk.InferenceError, match="Recorder reached"):
            _ = await replace(gateway, directory=ordinary).generate(request=changed)
        assert extract.attempts == ["extract"]
        assert not main.attempts
        record_observation.measure(
            "ordinary", primary=main.attempts, extract=extract.attempts, verify=verify.attempts
        )
        record_observation("ordinary")


def _hints(calls: list[tuple[str, list[str]]]) -> dk.NamedEntityHints:
    def predict(text: str, labels: list[str]) -> object:
        calls.append((text, labels))
        return [{"label": "role", "text": "recipient", "start": 26, "end": 35, "score": 0.95}]

    return dk.NamedEntityHints(predict=predict, profile="local-v1", labels=["role", "artifact"])


@pytest.mark.parametrize("route", ["primary", "EXTRACT", "VERIFY", "predictor"])
async def test_active_route_refused_before_generation(
    tmp_path: Path, record_observation: Observations, monkeypatch: pytest.MonkeyPatch, route: str
) -> None:
    script = Script(stop=True)
    predictions: list[tuple[str, list[str]]] = []
    detector = _hints(predictions)
    original = dk.LangGraphDiscoveryGateway(
        retain_responses=True,
        directory=tmp_path / "original",
        profile="policy",
        gateway=fixture_gateway(script),
        mention_detector=detector,
        stage_routes={
            stage: dk.DiscoveryStageRoute(gateway=fixture_gateway(script), profile=stage.value)
            for stage in (dk.DiscoveryStage.EXTRACT, dk.DiscoveryStage.VERIFY)
        },
    )
    copy = tmp_path / "copy"
    req, _ = await capture_lookup(tmp_path / "capture")
    _ = copy_checkpoints(original=tmp_path / "capture", directory=copy)
    before = snapshot(copy)
    isolated = OfflineRecovery.isolate(gateway=original, directory=copy)
    if route == "primary":
        broken = replace(isolated, gateway=fixture_gateway(script))
    elif route == "predictor":
        broken = replace(isolated, mention_detector=detector)
    else:
        stage = dk.DiscoveryStage[route]
        broken = replace(
            isolated, stage_routes={**isolated.stage_routes, stage: original.stage_routes[stage]}
        )

    def fault(
        *, gateway: dk.LangGraphDiscoveryGateway, directory: Path
    ) -> dk.LangGraphDiscoveryGateway:
        assert gateway is original
        assert directory == copy
        return broken

    entries: list[str] = []

    def forbidden(*_args: object, **_kwargs: object) -> None:
        entries.append("generate")
        raise AssertionError("Entered generation before confirming isolation")

    monkeypatch.setattr(OfflineRecovery, "isolate", staticmethod(fault))
    monkeypatch.setattr(dk.LangGraphDiscoveryGateway, "generate", forbidden)
    with pytest.raises(dk.InferenceError, match=f"Active .*{route}.*Disconnect") as caught:
        _ = await OfflineRecovery.recover(gateway=original, directory=copy, request=req)
    record_observation.checkpoint(
        before=before,
        after=snapshot(copy),
        generation=entries,
        diagnostic=str(caught.value),
        sends=script.attempts,
        predictions=len(predictions),
    )
    assert not entries
    assert not predictions
    assert not script.attempts


def _forbid_predictors(patch: pytest.MonkeyPatch) -> list[str]:
    entries: list[str] = []

    def forbidden(*_args: object, **_kwargs: object) -> None:
        entries.append("hints")
        raise AssertionError("Offline executor invoked a detector")

    def tripwire(_text: str, _labels: list[str]) -> None:
        entries.append("predict")
        raise AssertionError("Invoked the isolated prediction callback")

    patch.setattr(dk.NamedEntityHints, "__call__", forbidden)
    patch.setattr(recover_discovery, "_blocked_prediction", tripwire)
    return entries


async def test_predictor_recovery_and_resumption(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, record_observation: Observations
) -> None:
    calls: list[tuple[str, list[str]]] = []
    detector = _hints(calls)
    predict = detector.predict
    script = Script()
    gateway = dk.LangGraphDiscoveryGateway(
        retain_responses=True,
        directory=tmp_path / "source",
        gateway=fixture_gateway(script),
        profile="mentions",
        decisions_enabled=False,
        mention_detector=detector,
        evidence_bound=False,
    )
    request = make_request(name="delivery", text=POLICY, scope="Delivery operations", arm="hints")
    save = StageCheckpoints.save
    intermediate = tmp_path / "intermediate"

    def capture(self: StageCheckpoints, *, checkpoint: Checkpoint) -> None:
        save(self, checkpoint=checkpoint)
        if checkpoint.stage == "extract":
            _ = copy_checkpoints(original=gateway.directory, directory=intermediate)

    with monkeypatch.context() as patch:
        patch.setattr(StageCheckpoints, "save", capture)
        expected = await gateway.generate(request=request)
    assert calls == [(POLICY, ["role", "artifact"])]
    assert '"citations": [1]' in expected.output_json
    assert "delivery-time" in expected.output_json
    calls.clear()
    script.attempts.clear()
    offline = replace(gateway, gateway=None)

    with monkeypatch.context() as patch:
        entries = _forbid_predictors(patch)
        for name, hints in (
            ("completed", detector),
            ("profile", replace(detector, profile="v2")),
            ("label", replace(detector, labels=["role", "other"])),
            ("order", replace(detector, labels=["artifact", "role"])),
            ("restored", detector),
        ):
            directory = copy_checkpoints(original=gateway.directory, directory=tmp_path / name)
            await observe(
                record=record_observation,
                gateway=replace(offline, mention_detector=hints),
                directory=directory,
                request=request,
                expected=expected if hints is detector else NO_MATCH,
            )
            assert not calls
            assert not entries
            record_observation.measure(
                name, predictor=entries, original=len(calls), sends=script.attempts
            )
            assert not script.attempts
            record_observation(name)
        await observe(
            record=record_observation,
            gateway=offline,
            directory=intermediate,
            request=request,
            expected=("cannot run the mention detector", "completed checkpoint"),
        )
    record_observation.measure(
        "intermediate", predictor=entries, original=len(calls), sends=script.attempts
    )
    assert not calls
    assert not entries
    assert not script.attempts
    record_observation("intermediate")
    restored(
        source=gateway.directory,
        request=request,
        expected=expected,
        gateway=gateway,
        record=record_observation,
    )
    assert detector.predict is predict
    assert offline.mention_detector is detector
    assert detector.profile == "local-v1"
    assert tuple(detector.labels) == ("role", "artifact")
    ordinary = copy_checkpoints(original=intermediate, directory=tmp_path / "ordinary")
    assert await replace(gateway, directory=ordinary).generate(request=request) == expected
    assert calls == [(POLICY, ["role", "artifact"])]
    record_observation.measure("ordinary", predictor=len(calls), sends=script.attempts)
    assert script.attempts == ["coverage", "verify"]
    record_observation("ordinary")
