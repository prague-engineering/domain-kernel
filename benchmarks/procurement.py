"""Prepare, execute and score the real-document EU procurement benchmark."""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from secrets import token_hex
from time import monotonic
from typing import TYPE_CHECKING, Literal, override

from pydantic import TypeAdapter

from benchmarks.diagnostics.metrics import procurement_credit
from benchmarks.procurement_codex import CODEX_EFFORT, CODEX_PROFILE, CodexProcurementGateway
from benchmarks.procurement_data import (
    DEVELOPMENT_NOTICE,
    PER_STRATUM,
    STRATA,
    WORKSPACE,
    Corpus,
    GraderCapture,
    KeySet,
    PacketKey,
    Question,
    Record,
    capture_path,
    choose_packets,
    validate_capture,
    validate_corpus,
    validate_keys,
    write_json,
)
from benchmarks.procurement_run import (
    ATTEMPTS,
    WORKFLOW_VERSION,
    run_packet,
)
from benchmarks.procurement_score import (
    ARMS,
    Blind,
    Campaign,
    Judgments,
    Outcome,
    Submission,
    digest,
    review_counts,
    submission_campaign,
)
from domain_kernel import DomainKernelError, LiteLLMGateway, ModelRequest, ModelResponse
from domain_kernel.discovery.application.errors.truncated_response_error import (
    TruncatedResponseError,
)
from domain_kernel.discovery.application.protocols.model_gateway import ModelGateway
from domain_kernel.discovery.domain.policies.schema_discovery_policy import SchemaDiscoveryPolicy
from domain_kernel.discovery.infrastructure.checkpoints import Checkpoints
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec
from domain_kernel.shared.hashing import Hashing

if TYPE_CHECKING:
    from collections.abc import Sequence

    from pydantic_evals.reporting import EvaluationReport

    from benchmarks.evaluation import Evidence
    from benchmarks.procurement_data import Packet, Split
    from benchmarks.procurement_score import Arm, Judgment
    from domain_kernel.discovery.application.results.truncated_response import TruncatedResponse

type RunArm = Literal["open", "direct"]
type Backend = Literal["api", "codex"]


def _campaign_outputs(
    *, campaign: Campaign, judgments: Judgments, packet_ids: set[str], arms: tuple[Arm, ...]
) -> tuple[dict[tuple[str, Arm], Outcome], dict[str, Judgment]]:
    cases: dict[tuple[str, Arm], Outcome] = {(o.packet, o.arm): o for o in campaign.outcomes}
    reviews = {item.blind_id: item for item in judgments.packets}
    blind_ids = {row.blind.id for row in cases.values()}
    if (
        len(cases) != len(campaign.outcomes)
        or len(blind_ids) != len(cases)
        or len(reviews) != len(judgments.packets)
        or not reviews.keys() <= blind_ids
        or any(p not in packet_ids or arm not in arms for p, arm in cases)
    ):
        raise ValueError("Use distinct, expected run outcomes and original blind review IDs.")
    for (packet, arm), outcome in cases.items():
        if outcome.local_sha256 != digest(blind=outcome.blind):
            raise ValueError("Saved proposal contents differ from their run digest.")
        if (
            arm == "late"
            and (open_outcome := cases.get((packet, "open"))) is not None
            and open_outcome.local_sha256 != outcome.local_sha256
        ):
            raise ValueError("Late mapping must use the identical frozen draft.")
    return cases, reviews


def evaluate_procurement(
    *, corpus: Corpus, keys: KeySet, campaign: Campaign, judgments: Judgments
) -> EvaluationReport[str, Evidence, None]:
    """Grade saved outputs and preserve missing work and independent-review status."""
    packets = {p.id: p for p in corpus.packets if p.split == campaign.split}
    keys_by_packet = {k.packet: k for k in keys.packets}
    expected_arms: tuple[Arm, ...] = ARMS
    if campaign.protocol == "external":
        expected_arms = ("external",)
    elif campaign.split == "development":
        expected_arms = (*ARMS, "default-cap")
    cases, reviews = _campaign_outputs(
        campaign=campaign, judgments=judgments, packet_ids=set(packets), arms=expected_arms
    )

    from benchmarks import evaluation  # noqa: PLC0415 -- Records are framework-independent.

    roster: dict[str, tuple[str, Arm]] = {
        sha256(f"{campaign.corpus_sha256}/{campaign.split}/{packet}/{arm}".encode()).hexdigest()[
            :24
        ]: (packet, arm)
        for packet in packets
        for arm in expected_arms
    }

    def inspect_saved(identity: str) -> evaluation.Evidence:
        packet, arm = roster[identity]
        outcome = cases.get((packet, arm))
        if outcome is None:
            return evaluation.Evidence(
                identity=identity, delivery="absent", assessed=False, measures=()
            )
        review = reviews.get(outcome.blind.id)
        base = cases.get((packet, "open")) if arm == "late" else None
        shared = reviews.get(base.blind.id) if base else None
        graded = review is not None and (arm != "late" or shared is not None)
        counts = Counter[str]()
        if review is not None and graded:
            key = keys_by_packet[packet]
            counts, checked = review_counts(
                outcome=outcome, key=key, judgment=review, local_judgment=shared
            )
            counts.update(
                procurement_credit(
                    packet=packets[packet], review=checked, blind=outcome.blind, key=key
                )
            )
        return evaluation.Evidence(
            identity=identity,
            delivery="complete" if outcome.complete else "incomplete",
            assessed=graded,
            measures=tuple(sorted(counts.items())),
        )

    return evaluation.evaluate(assigned=tuple(roster), read=inspect_saved)


class ProviderCall(Record):
    """Provider cost and latency receipt without document text."""

    stage: str
    request: str
    request_fingerprint: str | None = None
    seconds: float
    input_tokens: int | None = None
    output_tokens: int | None = None
    model: str | None = None
    status: str
    sdk_attempt: int | None = None


@dataclass(frozen=True, kw_only=True)
class MeteredLuna(ModelGateway):
    """Observe the SDK's actual dispatches, including failed attempts."""

    provider: LiteLLMGateway | CodexProcurementGateway
    calls: list[ProviderCall] = field(default_factory=list[ProviderCall], compare=False)

    @property
    def supports_schema_discovery(self) -> bool:
        """Keep the provider's schema discovery contract."""
        return self.provider.supports_schema_discovery

    def input_ceiling(self, *, request: ModelRequest) -> int:
        """Preserve the provider's input accounting for bounded stage requests."""
        return self.provider.input_ceiling(request=request)

    @override
    async def generate(self, *, request: ModelRequest) -> ModelResponse:
        """Meter each dispatch without adding retry or transport policy."""
        fingerprint = Hashing.hash_json(
            value=RecordCodec.to_value(
                value=(
                    request.request_id,
                    request.scope,
                    request.instructions,
                    request.context_json,
                    request.response_schema_json,
                    tuple((part.text, part.evidence, part.is_table) for part in request.inputs),
                    request.max_output_tokens,
                    request.use_provider_output_limit,
                )
            )
        ).value
        attempt = None
        if request.provider_stage in SchemaDiscoveryPolicy.COMPACT_STAGES:
            frame = TypeAdapter(dict[str, object]).validate_json(request.context_json or "{}")
            value = frame.get("attempt")
            if type(value) is int:
                attempt = value
        started = monotonic()
        reply: ModelResponse | TruncatedResponse | None = None
        status = "failed"
        try:
            reply = await self.provider.generate(request=request)
        except TruncatedResponseError as error:
            reply = error.response
            status = "truncated"
            raise
        else:
            status = "complete"
            return reply
        finally:
            self.calls.append(
                ProviderCall(
                    stage=request.provider_stage or "unspecified",
                    request=request.request_id,
                    request_fingerprint=fingerprint,
                    seconds=monotonic() - started,
                    input_tokens=reply.input_tokens if reply else None,
                    output_tokens=reply.output_tokens if reply else None,
                    model=reply.model_id if reply else None,
                    status=status,
                    sdk_attempt=attempt,
                )
            )


def _retry_count(*, calls: Sequence[ProviderCall]) -> int:
    failed: set[str] = set()
    retries = 0
    for call in calls:
        if call.sdk_attempt is not None:
            retries += int(call.sdk_attempt > 1)
            continue
        fingerprint = call.request_fingerprint
        if fingerprint is None:
            continue
        retries += int(fingerprint in failed)
        if call.status == "failed":
            failed.add(fingerprint)
        else:
            failed.discard(fingerprint)
    return retries


def _costed(*, outcome: Outcome, calls: Sequence[ProviderCall], backend: Backend) -> Outcome:
    inputs = sum(call.input_tokens or 0 for call in calls)
    outputs = sum(call.output_tokens or 0 for call in calls)
    priced = backend == "api" and all(
        c.input_tokens is not None
        and c.output_tokens is not None
        and c.model is not None
        and c.model.removeprefix("openai/").startswith("gpt-6-luna")
        for c in calls
    )
    provider_seconds = sum(call.seconds for call in calls)
    return outcome.model_copy(
        update={
            "provider_seconds": provider_seconds,
            "latency_seconds": provider_seconds
            if outcome.arm == "late"
            else outcome.latency_seconds,
            "input_tokens": inputs,
            "output_tokens": outputs,
            "cost_usd": (inputs + 5 * outputs) / 10_000_000 if priced else None,
            "retries": _retry_count(calls=calls),
        }
    )


class Options(argparse.Namespace):
    """Explicit benchmark command inputs."""

    command: str = ""
    root: Path = WORKSPACE
    corpus: Path | None = None
    output: Path | None = None
    judgments: Path | None = None
    submission: Path | None = None
    inputs_only: bool = False
    split: Split | None = None


def prepare(*, options: Options) -> None:
    """Select a frozen public corpus and export the private review contract."""
    path = options.corpus or options.root / "candidate-corpus.json"
    candidates = Corpus.model_validate_json(path.read_bytes())
    counts = Counter(p.stratum for p in candidates.packets)
    report = options.root / "preparation.json"
    shortfall = {s: PER_STRATUM - counts[s] for s in STRATA if counts[s] < PER_STRATUM}
    if shortfall:
        write_json(
            path=report,
            value={
                "status": "corpus_shortfall",
                "candidate_packets": len(candidates.packets),
                "by_stratum": dict(counts),
                "missing_by_stratum": shortfall,
            },
        )
        msg = f"Corpus shortfall: {shortfall}. See {report}."
        raise ValueError(msg)
    selected = choose_packets(
        groups={
            stratum: [(p.id, p.group) for p in candidates.packets if p.stratum == stratum]
            for stratum in STRATA
        }
    )
    corpus = candidates.model_copy(
        update={
            "packets": tuple(
                p.model_copy(update={"split": selected[p.id]})
                for p in sorted(candidates.packets, key=lambda row: row.id)
                if p.id in selected
            ),
        }
    )
    validate_corpus(corpus=corpus, root=options.root / "public")
    manifest_path = options.root / "corpus.json"
    if manifest_path.exists() or (options.root / "grader" / "key-for-review.json").exists():
        raise ValueError("Prepare into a new corpus workspace to preserve frozen captures.")
    draft_path = options.root / "grader" / "draft-keys.json"
    drafts = (
        TypeAdapter(dict[str, PacketKey]).validate_json(draft_path.read_bytes())
        if draft_path.is_file()
        else {}
    )
    if any(
        key.packet != packet_id or key.procurement_reviewer or key.ontology_reviewer
        for packet_id, key in drafts.items()
    ):
        raise ValueError("Draft keys must match their packet IDs and carry no reviewer sign-off.")
    write_json(path=manifest_path, value=corpus)
    key = KeySet(
        corpus_sha256=sha256(manifest_path.read_bytes()).hexdigest(),
        packets=tuple(drafts.get(p.id) or PacketKey(packet=p.id) for p in corpus.packets),
    )
    write_json(path=options.root / "grader" / "key-for-review.json", value=key)
    write_json(path=report, value={"status": "awaiting_key_review", "selected": selected})


def _inputs(*, root: Path) -> tuple[Corpus, str]:
    data = (root / "corpus.json").read_bytes()
    corpus = Corpus.model_validate_json(data)
    validate_corpus(corpus=corpus, root=root / "public")
    return corpus, sha256(data).hexdigest()


def _frozen(*, root: Path, split: Split | None = None) -> tuple[Corpus, KeySet, str, str]:
    corpus, corpus_hash = _inputs(root=root)
    private = root / "grader"
    split_key = private / f"reviewed-key-{split}.json" if split else None
    private_key = split_key if split_key and split_key.is_file() else private / "reviewed-key.json"
    if not private_key.is_file():
        raise ValueError(
            "Independent procurement and ontology reviewers must freeze reviewed-key.json."
        )
    raw_key = private_key.read_bytes()
    key = KeySet.model_validate_json(raw_key)
    validate_keys(
        keys=key, corpus=corpus, corpus_sha256=corpus_hash, private_root=private, split=split
    )
    return corpus, key, corpus_hash, sha256(raw_key).hexdigest()


def _ontology(*, root: Path) -> GraderCapture:
    private = root / "grader"
    pin = GraderCapture.model_validate_json((private / "ontology.json").read_bytes())
    if pin.version != "ePO 5.2.0":
        raise ValueError("Use the pinned ePO 5.2.0 core.")
    validate_capture(path=capture_path(root=private, file=pin.file), expected=pin.sha256)
    return pin


def _options() -> Options:
    parser = argparse.ArgumentParser(prog="python -m benchmarks.procurement")
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("prepare", "validate", "smoke", "submit", "evaluate"):
        action = sub.add_parser(command)
        _ = action.add_argument("--root", type=Path, default=WORKSPACE)
        if command == "prepare":
            _ = action.add_argument("--corpus", type=Path)
        if command == "validate":
            _ = action.add_argument("--inputs-only", action="store_true")
            _ = action.add_argument("--split", choices=("development", "locked"))
        if command in ("smoke", "submit", "evaluate"):
            _ = action.add_argument("--output", required=True, type=Path)
        if command == "submit":
            _ = action.add_argument("--submission", required=True, type=Path)
        if command == "evaluate":
            _ = action.add_argument("--judgments", type=Path)
    return parser.parse_args(namespace=Options())


def _failed(*, packet: Packet, arm: RunArm, detail: str, started: float) -> tuple[Outcome, ...]:
    blind = Blind(id=token_hex(12))
    outcome = Outcome(
        packet=packet.id,
        arm=arm,
        complete=False,
        status="failed",
        blind=blind,
        local_sha256=digest(blind=blind),
        latency_seconds=monotonic() - started,
        failures=(detail,),
    )
    if arm != "open":
        return (outcome,)
    return (
        outcome,
        outcome.model_copy(
            update={"arm": "late", "blind": Blind(id=token_hex(12)), "latency_seconds": 0.0}
        ),
    )


async def _smoke(*, root: Path, output: Path) -> None:
    corpus, manifest_hash = _inputs(root=root)
    original = next(p for p in corpus.packets if p.id == DEVELOPMENT_NOTICE)
    source = original.sources[0].model_copy(update={"pages": (5,)})
    packet = original.model_copy(
        update={
            "purpose": "Model how a lot is linked to a reported award outcome.",
            "questions": (
                Question(
                    id="CQ-smoke",
                    text="How do we represent a lot that closed without a winner?",
                ),
            ),
            "sources": (source,),
        }
    )
    provider = MeteredLuna(provider=CodexProcurementGateway())
    await asyncio.to_thread(output.mkdir, parents=True, exist_ok=False)
    write_json(
        path=output / "protocol.json",
        value={
            "purpose": "technical smoke",
            "backend": "codex",
            "profile": CODEX_PROFILE,
            "model": provider.provider.model,
            "reasoning_effort": CODEX_EFFORT,
            "workflow": WORKFLOW_VERSION,
            "corpus_sha256": manifest_hash,
            "packet": packet.id,
            "source": source.model_dump(mode="json"),
            "stage_attempts": ATTEMPTS,
            "runner_retries": 0,
            "review_cap": 128,
        },
    )
    started = monotonic()
    try:
        (outcome,) = await run_packet(
            packet=packet,
            arm="open",
            root=root / "public",
            workspace=output / "case",
            provider=provider,
            pack=None,
            profile=CODEX_PROFILE,
        )
    except (DomainKernelError, OSError, ValueError) as error:
        outcome = _failed(packet=packet, arm="open", detail=str(error), started=started)[0]
    write_json(
        path=output / "provider-calls.json",
        value=[call.model_dump(mode="json") for call in provider.calls],
    )
    measured = _costed(outcome=outcome, calls=provider.calls, backend="codex")
    write_json(path=output / "result.json", value=measured)
    if not measured.complete or not measured.blind.proposals:
        raise ValueError(
            "The Codex smoke did not produce a complete review draft. See result.json."
        )


def _write_blind(*, directory: Path, packet: Packet, blind: Blind) -> None:
    write_json(
        path=directory / f"{blind.id}.json",
        value={
            "scenario": packet.purpose,
            "questions": [q.model_dump(mode="json") for q in packet.questions],
            "sources": [s.model_dump(mode="json") for s in packet.sources],
            **blind.model_dump(mode="json"),
        },
    )


def _submit(*, root: Path, output: Path, source: Path) -> None:
    submission = Submission.model_validate_json(source.read_bytes())
    corpus, _, public_hash, key_hash = _frozen(root=root, split=submission.split)
    if submission.corpus_sha256 != public_hash:
        raise ValueError("Submit against the exact public corpus manifest.")
    campaign = submission_campaign(submission=submission, corpus=corpus, keys_sha256=key_hash)
    packets = {packet.id: packet for packet in corpus.packets}
    output.mkdir(parents=True, exist_ok=False)
    for outcome in campaign.outcomes:
        _write_blind(
            directory=output / "blind", packet=packets[outcome.packet], blind=outcome.blind
        )
    write_json(path=output / "private-index.json", value=campaign)


def _evaluate(*, options: Options, output: Path) -> None:
    campaign = Campaign.model_validate_json((output / "private-index.json").read_bytes())
    corpus, keys, public_hash, key_hash = _frozen(root=options.root, split=campaign.split)
    if campaign.corpus_sha256 != public_hash or campaign.keys_sha256 != key_hash:
        raise ValueError("Run artifacts require their original public manifest and private key.")
    judgments = (
        Judgments.model_validate_json(options.judgments.read_bytes())
        if options.judgments is not None
        else Judgments(packets=())
    )
    report = evaluate_procurement(corpus=corpus, keys=keys, campaign=campaign, judgments=judgments)

    Checkpoints.write_private(
        path=output / "evaluation.json",
        payload=report.analyses[0].model_dump_json(indent=2).encode(),
    )


def main() -> None:
    """Dispatch an explicit campaign command."""
    options = _options()
    if options.command == "prepare":
        prepare(options=options)
    elif options.command == "validate":
        _ = (
            _inputs(root=options.root)
            if options.inputs_only
            else _frozen(root=options.root, split=options.split)
        )
        _ = _ontology(root=options.root)
    elif options.output is None:
        raise ValueError("Select a campaign output directory.")
    elif options.command == "smoke":
        asyncio.run(_smoke(root=options.root, output=options.output))
    elif options.command == "submit" and options.submission is not None:
        _submit(root=options.root, output=options.output, source=options.submission)
    elif options.command == "evaluate":
        _evaluate(options=options, output=options.output)


if __name__ == "__main__":
    main()
