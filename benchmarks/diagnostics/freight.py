"""Measure the installed procurement paths with an original synthetic freight page."""

import asyncio
import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from time import monotonic_ns
from typing import Literal, override

from pydantic import BaseModel

from benchmarks.diagnostics.protocol import Limits, Profile
from benchmarks.diagnostics.recording import Conditions, Recorder, Specification, Work, envelope
from benchmarks.diagnostics.trace import (
    Arm,
    Artifact,
    Key,
    Reading,
    Stage,
    Trace,
    fingerprint,
)
from benchmarks.procurement_data import Packet, Question, Source
from benchmarks.procurement_run import DirectDraft, run_packet
from benchmarks.procurement_score import Blind
from domain_kernel import (
    Client,
    ClientConfiguration,
    DomainKernelError,
    ModelGateway,
    ModelRequest,
    ModelResponse,
)

type Mode = Literal["positive", "reversed", "malformed", "rejected", "worsened"]
PAGE = b"quote,invoice\nFreight estimate USD 80,Final freight charge USD 95\n"
SOURCE = "f799fd1a5c28e126decf8b2876c26ff50157792d8f1849f96b24d1a98f32a681"
PARSER = "69e220b97b4f1f98c8a7b013479c3a50e29de0f62ae76e684d3d37598683ba6c"
PARSED = "d6fad806e4b57a41b8314d503a698db123110a8bc9f1b5029a1c337c1a2d7d01"
ISSUED = "ba22c603549168ea88be62f113170dc61ba6937037f1183d82e07a4b1c810874"
DRAFT = Specification(
    stage="schema-compact-draft",
    instructions="76084995115cade0b05ae7eccefd5b8bf57e182a064e6eccb642f2233a689990",
    response_schema="0d7a6eea814034dabbcaf8b6f050784ba0113a6c94cca82d1be53f1a1f68ba51",
    groups=(ISSUED,),
)
REVIEW = Specification(
    stage="schema-compact-repair",
    instructions="ffc4bdd5c6006b663a583a384531922fc6e9e67b1896f83292c3fae91ed07f6b",
    response_schema="95f58c55c816707db4e465e72e7acca2fdb7c458c2509b00f982da1b08ba6645",
    groups=(ISSUED,),
)
DIRECT = Specification(
    stage="procurement_direct",
    instructions="5fdeb32729919e5f8c655a9aa9b4d05bd66f2440b4c6956613e5a53f702dd490",
    response_schema="cb37e86e08e84561ed0dcdfbf849357fa6ec32bcdfd50a34351228d6bd228a16",
    groups=(PARSED,),
)
PROFILE = Profile(
    name="freight-script-v1",
    route="local",
    endpoint="in-process",
    model="script/v1",
    decoding="literal",
    limits=Limits(
        context_tokens=32768,
        calls=4,
        input_tokens=98304,
        output_tokens=32768,
        input_bytes=524288,
        output_bytes=524288,
        deadline_s=600,
        spend_micro_usd=0,
    ),
    cost_basis="no external inference",
)
QUESTION = Question(id="charges", text="Which freight amounts must remain distinct?")
EXPECTED = ("estimate=Freight estimate USD 80", "final=Final freight charge USD 95")


def packet() -> Packet:
    """Supply only public questions and page identity to both reader arms."""
    return Packet(
        id="freight",
        procedure="freight",
        buyer="warehouse",
        group="freight",
        stratum="single",
        split="development",
        published=date(2026, 1, 1),
        purpose="Track freight billing.",
        questions=(QUESTION,),
        sources=(
            Source(
                id="page",
                file="page.csv",
                sha256=SOURCE,
                url="urn:synthetic:page",
                publisher="warehouse",
                format="csv",
                role="observed_practice",
                reuse="synthetic",
            ),
        ),
    )


def _concepts(*, reverse: bool) -> list[dict[str, object]]:
    values = ["Freight estimate USD 80", "Final freight charge USD 95"]
    if reverse:
        values.reverse()
    return [
        {
            "name": name,
            "display_name": name.title(),
            "meaning": meaning,
            "question_ids": ["charges"],
            "witnesses": [f"E1.{position}"],
            "modality": "descriptive",
            "qualifiers": [],
            "applicability": "Freight billing.",
        }
        for position, (name, meaning) in enumerate(
            zip(("estimate", "final"), values, strict=True), 1
        )
    ]


def _reply(stage: str, mode: Mode) -> str:
    if mode == "malformed":
        return '{"concepts":'
    concepts = _concepts(reverse=mode == "reversed")
    if stage == DRAFT.stage:
        return json.dumps(
            {"concepts": concepts, "relationships": [], "questions": [], "unresolved_facets": []}
        )
    if stage == DIRECT.stage:
        return json.dumps(
            {
                "proposals": [
                    {
                        "id": entry["name"],
                        "title": entry["display_name"],
                        "meaning": entry["meaning"],
                        "kind": "concept",
                        "source": None,
                        "target": None,
                        "conditions": [],
                        "evidence": [{"citation": 1, "quote": entry["meaning"]}],
                        "rule": None,
                    }
                    for entry in concepts
                ],
                "clarifications": [],
            }
        )
    if stage != REVIEW.stage:
        raise ValueError("Unexpected scripted stage")
    checks = [
        {
            "facet_id": 1,
            "example": None,
            "contrast": None,
            "status": "supported",
            "concepts": ["estimate", "final"],
            "links": [],
            "witnesses": ["E1.99"] if mode == "rejected" else ["E1.1", "E1.2"],
            "reason": "Quoted and billed separately.",
        }
    ]
    return json.dumps(
        {
            "upsert": {
                "concepts": _concepts(reverse=True) if mode == "worsened" else [],
                "relationships": [],
                "questions": [],
            },
            "drop": [],
            "label_edits": [],
            "label_flags": [],
            "checks": checks,
        }
    )


@dataclass(kw_only=True)
class Script(ModelGateway):
    """Independently count transport arrivals. No external gateway or key."""

    mode: Mode
    arrivals: list[ModelRequest] = field(default_factory=list[ModelRequest])

    @override
    async def generate(self, *, request: ModelRequest) -> ModelResponse:
        self.arrivals.append(request)
        return ModelResponse(
            output_json=_reply(request.provider_stage or "", self.mode),
            model_id="script/v1",
            input_tokens=0,
            output_tokens=None,
        )


class _Concept(BaseModel):
    name: str
    meaning: str
    witnesses: tuple[str, ...]


class _Draft(BaseModel):
    concepts: tuple[_Concept, ...]


class _Edits(BaseModel):
    upsert: _Draft


class _Frame(BaseModel):
    competency_questions: tuple[Question, ...] = ()
    question_scope: dict[str, str] | None = None
    original_passages: tuple[int, ...] | None = None
    draft: _Draft | None = None


def _concept_values(draft: _Draft) -> tuple[str, ...]:
    return tuple(sorted(f"{item.name}={item.meaning}" for item in draft.concepts))


def _from_text(text: str) -> tuple[str, ...]:
    return tuple(pair for pair in EXPECTED if pair.partition("=")[2] in text)


def _proposals(blind: Blind) -> tuple[str, ...]:
    return tuple(sorted(f"{item.title.lower()}={item.meaning}" for item in blind.proposals))


async def _reopen(workspace: Path) -> tuple[str, ...]:
    client = Client(config=ClientConfiguration(base_dir=workspace / "sdk"))
    project = await client.get_project(name="discovery")
    model = await project.get_model(name="observed")
    rows: list[str] = []
    async for case in model.iter_review_cases():
        if case.proposal_ids:
            rows.extend(f"{d.display_name.lower()}={d.meaning}" for d in case.definitions)
    return tuple(sorted(rows))


def _questions(script: Script) -> str:
    if not script.arrivals:
        return fingerprint(b"")
    frame = _Frame.model_validate_json(script.arrivals[0].context_json or "{}")
    return fingerprint(
        b"".join(question.model_dump_json().encode() for question in frame.competency_questions)
    )


class Result(Artifact):
    """Preserve raw calls, terminal proposals and the independent reopening."""

    work: Work
    trace: Trace
    terminal: Blind | None
    contract: tuple[Specification, ...]


def _mark(
    values: tuple[str, ...],
    evidence: str,
    *,
    attempt: str | None = None,
    elapsed: int | None = None,
    failure: str | None = None,
) -> Reading:
    return Reading(
        value=values, evidence=evidence, elapsed_ns=elapsed, receipt=attempt, failure=failure
    )


def _first(work: Work, readings: dict[Stage, Reading]) -> None:
    send = work.attempts[0]
    raw = send.raw
    if not raw:
        return
    try:
        if work.arm == "open":
            draft = _Draft.model_validate_json(raw)
            values = _concept_values(draft)
            cited = tuple(
                sorted(
                    f"{c.name}={c.meaning}"
                    for c in draft.concepts
                    if c.witnesses == ({"estimate": "E1.1", "final": "E1.2"}.get(c.name),)
                )
            )
        else:
            direct = DirectDraft.model_validate_json(raw)
            values = tuple(sorted(f"{c.id}={c.meaning}" for c in direct.proposals))
            cited = tuple(
                sorted(
                    f"{c.id}={c.meaning}"
                    for c in direct.proposals
                    if any(
                        e.citation == 1 and e.quote == c.meaning and e.quote.encode() in PAGE
                        for e in c.evidence
                    )
                )
            )
    except ValueError:
        readings[Stage.RAW] = _mark(
            (),
            "first response",
            attempt=send.identity,
            elapsed=send.elapsed_ns,
            failure="malformed output",
        )
        return
    readings[Stage.RAW] = _mark(
        values, "first response", attempt=send.identity, elapsed=send.elapsed_ns
    )
    readings[Stage.CITED] = _mark(cited, "independent witness check", attempt=send.identity)


def _review(work: Work, request: ModelRequest, readings: dict[Stage, Reading]) -> bool | None:
    frame = _Frame.model_validate_json(request.context_json or "{}")
    send = work.attempts[1]
    if not frame.draft or not send.raw:
        return None
    original = _concept_values(frame.draft)
    readings[Stage.NORMALIZED] = _mark(original, "draft visible to review", attempt=send.identity)
    edits = _Edits.model_validate_json(send.raw).upsert
    readings[Stage.AUTOMATED] = _mark(
        _concept_values(edits) if edits.concepts else original,
        "whole-graph edit response and check status",
        attempt=send.identity,
        elapsed=send.elapsed_ns,
        failure=None if work.terminal == "complete" else "incomplete review",
    )
    return False if work.terminal == "complete" else None


async def _trace(*, work: Work, script: Script, terminal: Blind | None, workspace: Path) -> Trace:
    key = Key(
        family="freight",
        variant=script.mode,
        source=SOURCE,
        parser=PARSER,
        capture=PARSED,
        question=QUESTION.id,
        arm=work.arm,
        profile=PROFILE.name,
        run="cold-1",
        observable="charge roles",
        origin="synthetic",
    )
    readings = {Stage.ORIGINAL: _mark(_from_text(PAGE.decode()), "page.csv A2:B2")}
    if not script.arrivals:
        return Trace.collect(key=key, expected=EXPECTED, readings=readings, stopped=Stage.PARSED)
    first = script.arrivals[0]
    frame = _Frame.model_validate_json(first.context_json or "{}")
    project = await Client(config=ClientConfiguration(base_dir=workspace / "sdk")).get_project(
        name="discovery"
    )
    excerpt = (await project.get_evidence(evidence=first.inputs[0].evidence[0])).excerpt
    if fingerprint(excerpt.encode()) != PARSED:
        raise ValueError("Capture drift")
    readings[Stage.PARSED] = _mark(_from_text(excerpt), "reopened parsed cells")
    if frame.original_passages == (1,) or work.arm == "direct":
        readings[Stage.SELECTED] = _mark(_from_text(excerpt), "entire single record")
    readings[Stage.ISSUED] = _mark(
        _from_text(first.inputs[0].text), "effective input", attempt=work.attempts[0].identity
    )
    _first(work, readings)
    if (raw := readings.get(Stage.RAW)) and raw.failure and work.terminal != "complete":
        return Trace.collect(key=key, expected=EXPECTED, readings=readings, stopped=Stage.RAW)
    gap = None
    if len(script.arrivals) > 1 and script.arrivals[1].provider_stage == REVIEW.stage:
        gap = _review(work, script.arrivals[1], readings)
    if terminal is not None and work.arm == "open":
        readings[Stage.RECONCILED] = _mark(_proposals(terminal), "terminal proposals")
        readings[Stage.REOPENED] = _mark(await _reopen(workspace), "fresh SQLite client")
    elif terminal is not None:
        readings[Stage.NORMALIZED] = _mark(_proposals(terminal), "direct proposal projection")
    return Trace.collect(key=key, expected=EXPECTED, readings=readings, grounded_gap=gap)


def _prepare(workspace: Path) -> Path:
    if fingerprint(PAGE) != SOURCE:
        raise ValueError("Changed original page")
    workspace.mkdir(mode=0o700)
    root = workspace / "inputs"
    root.mkdir(mode=0o700)
    _ = (root / "page.csv").write_bytes(PAGE)
    return root


async def exercise(*, workspace: Path, arm: Arm, mode: Mode) -> Result:
    """Exercise one isolated synthetic packet, retaining failures and transport receipts."""
    root = await asyncio.to_thread(_prepare, workspace)
    script = Script(mode=mode)
    recorder = Recorder(transport=script)
    terminal = None
    started = monotonic_ns()
    try:
        (outcome,) = await run_packet(
            packet=packet(),
            arm=arm,
            root=root,
            workspace=workspace,
            provider=recorder,
            pack=None,
            profile=PROFILE.name,
        )
    except (ValueError, OSError, DomainKernelError) as error:
        status = "failed"
        reason = type(error).__name__
    else:
        status = "complete" if outcome.complete else "incomplete"
        reason = outcome.status
        terminal = outcome.blind
    elapsed = monotonic_ns() - started
    conditions = Conditions(
        profile=PROFILE,
        evidence=SOURCE,
        questions=_questions(script),
        schema_meaning=fingerprint(b"two distinct cited concepts"),
        retrieval=PARSED,
        order=1 if arm == "open" else 2,
        work="cold",
    )
    work = Work(
        arm=arm,
        conditions=conditions,
        attempts=tuple(recorder.attempts),
        transport_identities=tuple(
            f"{n}/{fingerprint(envelope(r).encode())}" for n, r in enumerate(script.arrivals, 1)
        ),
        cost_micro_usd=0,
        context_tokens=None,
        elapsed_ns=elapsed,
        terminal=status,
        reason=reason,
    )
    trace = await _trace(work=work, script=script, terminal=terminal, workspace=workspace)
    return Result(
        work=work,
        trace=trace,
        terminal=terminal,
        contract=(DRAFT, REVIEW) if arm == "open" else (DIRECT,),
    )
