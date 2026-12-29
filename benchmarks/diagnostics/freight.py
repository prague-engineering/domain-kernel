"""Measure the installed procurement paths with an original synthetic freight page."""

import asyncio
import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from time import monotonic_ns
from typing import Literal, override

from pydantic import BaseModel, Field

from benchmarks.diagnostics.observations import inspect_trace, receipts
from benchmarks.diagnostics.protocol import Limits, Profile
from benchmarks.diagnostics.recording import Conditions, Recorder, Specification, Work, envelope
from benchmarks.diagnostics.trace import (
    Arm,
    Artifact,
    Defect,
    Key,
    Reading,
    Stage,
    Trace,
    fingerprint,
)
from benchmarks.diagnostics.views import RecordedBlind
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
from domain_kernel.discovery.infrastructure.checkpoints import Checkpoints

type Mode = Literal[
    "positive",
    "reversed",
    "malformed",
    "rejected",
    "worsened",
    "targeted",
    "bad-review",
    "dropped",
    "partial",
    "conflated",
    "unissued",
    "off-topic",
    "recovered",
]
PAGE = b"quote,invoice\nFreight estimate USD 80,Final freight charge USD 95\n"
SOURCE = "f799fd1a5c28e126decf8b2876c26ff50157792d8f1849f96b24d1a98f32a681"
PARSER = "69e220b97b4f1f98c8a7b013479c3a50e29de0f62ae76e684d3d37598683ba6c"
PARSED = "d6fad806e4b57a41b8314d503a698db123110a8bc9f1b5029a1c337c1a2d7d01"
ISSUED = "ba22c603549168ea88be62f113170dc61ba6937037f1183d82e07a4b1c810874"
DRAFT = Specification(
    template="356a44a318485675f4dd151bba10409fa25fa842e320bf8605d4e8c73e9cd8d8",
    stage="schema-compact-draft",
    instructions="76084995115cade0b05ae7eccefd5b8bf57e182a064e6eccb642f2233a689990",
    response_schema="0d7a6eea814034dabbcaf8b6f050784ba0113a6c94cca82d1be53f1a1f68ba51",
    groups=(ISSUED,),
)
REVIEW = Specification(
    template="6f77db0349d1089ee07851287e59508cfeadeb3d0689d214c889e26ed36f8bff",
    stage="schema-compact-repair",
    instructions="ffc4bdd5c6006b663a583a384531922fc6e9e67b1896f83292c3fae91ed07f6b",
    response_schema="95f58c55c816707db4e465e72e7acca2fdb7c458c2509b00f982da1b08ba6645",
    groups=(ISSUED,),
)
TARGETED = Specification(
    stage=REVIEW.stage,
    template="866d64843564d1650714ab6dc190741461ca4c70763d8aca013a85381c778365",
    instructions="b08355465372b203b8dfe87c16b000bcd701a2ecb79e64ba418febfa4aecdda4",
    response_schema=REVIEW.response_schema,
    groups=(ISSUED,),
)
DIRECT = Specification(
    template="c30ba4ed0c2687394a1e3983ef437b0ab336aafabab99887b4fb81382f7fc3e7",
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
        context_tokens=131072,
        per_send_input=65536,
        per_send_output=65536,
        calls=4,
        input_tokens=98304,
        output_tokens=65536,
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


def _case_concepts(mode: Mode) -> list[dict[str, object]]:
    concepts = _concepts(reverse=mode == "reversed")
    if mode == "conflated":
        return concepts[:1]
    if mode == "unissued":
        concepts[0]["witnesses"] = ["E1.99"]
    elif mode == "off-topic":
        concepts[0]["question_ids"] = ["other"]
    return concepts


def _reply(stage: str, mode: Mode, *, targeted: bool = False) -> str:
    if mode == "malformed":
        return '{"concepts":'
    concepts = _case_concepts(mode)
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
    if mode == "bad-review":
        return '{"upsert":'
    gap = mode == "targeted" and not targeted
    link: dict[str, object] = {
        "name": "invoices",
        "source": "estimate",
        "target": "final",
        "condition_slots": [],
    }
    remaining = ["estimate", "final"]
    if mode in ("dropped", "unissued", "off-topic"):
        remaining = ["final"]
    elif mode == "conflated":
        remaining = ["estimate"]
    checks = [
        {
            "facet_id": 1,
            "example": "Freight estimate USD 80" if gap else None,
            "contrast": None,
            "status": "missing_model" if gap else "supported",
            "concepts": remaining,
            "links": [link] if gap else [],
            "witnesses": ["E1.99"] if mode == "rejected" else ["E1.1", "E1.2"],
            "reason": "Missing relationship." if gap else "Checked the proposal.",
        }
    ]
    edits = _concepts(reverse=True) if mode == "worsened" or targeted else []
    if mode == "partial":
        edits = concepts[1:]
    return json.dumps(
        {
            "upsert": {
                "concepts": edits,
                "relationships": [],
                "questions": [],
            },
            "drop": ["estimate"] if mode == "dropped" else [],
            "label_edits": [],
            "label_flags": [],
            "checks": checks,
        }
    )


@dataclass(kw_only=True)
class Script(ModelGateway):
    """Independently count transport arrivals. No external gateway or key."""

    mode: Mode
    supports_schema_discovery: bool = True
    arrivals: list[ModelRequest] = field(default_factory=list[ModelRequest])

    @override
    async def generate(self, *, request: ModelRequest) -> ModelResponse:
        self.arrivals.append(request)
        frame = _Frame.model_validate_json(request.context_json or "{}")
        mode: Mode = (
            "malformed" if self.mode == "recovered" and len(self.arrivals) == 1 else self.mode
        )
        return ModelResponse(
            output_json=_reply(
                request.provider_stage or "", mode, targeted=frame.phase == "targeted"
            ),
            model_id="script/v1",
            provider_endpoint=PROFILE.endpoint,
            input_tokens=0,
            output_tokens=None,
        )


class _Concept(BaseModel):
    name: str
    meaning: str
    witnesses: tuple[str, ...]


class _Draft(BaseModel):
    concepts: tuple[_Concept, ...]


class _Check(BaseModel):
    status: str


class _Edits(BaseModel):
    upsert: _Draft
    drop: tuple[str, ...]
    checks: tuple[_Check, ...]

    def project(self, draft: _Draft) -> tuple[str, ...]:
        """Apply the proposed delta only. Later observations determine admission."""
        concepts = {c.name: c.meaning for c in draft.concepts if c.name not in self.drop}
        concepts.update({c.name: c.meaning for c in self.upsert.concepts})
        return tuple(sorted(f"{key}={value}" for key, value in concepts.items()))


class _Frame(BaseModel):
    competency_questions: tuple[Question, ...] = ()
    question_scope: dict[str, str] | None = None
    original_passages: tuple[int, ...] | None = None
    draft: _Draft | None = None
    phase: str | None = Field(default=None, alias="review_pass")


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
    terminal: RecordedBlind | None
    contract: tuple[Specification, ...]

    def losses(self) -> tuple[Defect, ...]:
        """Recover the two scripted failed reviews only with their actual exchange."""
        sends = receipts(self.work)
        failed = sends.get(Stage.AUTOMATED)
        if (
            self.work.transport_identities != tuple(a.identity for a in self.work.attempts)
            or self.work.terminal != "incomplete"
            or not failed
            or failed is not self.work.attempts[-1]
            or not any(r.stage == Stage.AUTOMATED and r.state == "failed" for r in self.trace.rows)
        ):
            return self.trace.defects()
        return inspect_trace(
            self.trace,
            sends=sends,
            edits=(),
            duration_ns=self.work.elapsed_ns,
            rejected=failed.exchange(),
        ).losses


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
    if raw is None:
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
            direct = DirectDraft.model_validate_json(raw, strict=True)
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


def _reviews(work: Work, script: Script, readings: dict[Stage, Reading]) -> bool | None:
    """Observe whole-graph and targeted work independently, even on a failed check."""
    gap = None
    for request, send in zip(script.arrivals, work.attempts, strict=True):
        if request.provider_stage != REVIEW.stage:
            continue
        frame = _Frame.model_validate_json(request.context_json or "{}")
        if not frame.draft:
            continue
        original = _concept_values(frame.draft)
        if frame.phase == "whole-graph":
            stage = Stage.AUTOMATED
            readings[Stage.NORMALIZED] = _mark(
                original, "draft visible to review", attempt=send.identity
            )
        elif frame.phase == "targeted":
            stage = Stage.REPAIR
            gap = True
        else:
            continue
        failure = None
        values: tuple[str, ...] = ()
        try:
            edits = _Edits.model_validate_json(send.raw or "")
        except ValueError:
            failure = "malformed review output" if send.raw is not None else "review unavailable"
        else:
            values = edits.project(frame.draft)
            if send.sequence == len(work.attempts) and work.terminal != "complete":
                failure = "incomplete review"
            elif stage == Stage.AUTOMATED and edits.checks:
                gap = any(check.status == "missing_model" for check in edits.checks)
        readings[stage] = _mark(
            values,
            f"{send.stage} proposed delta and check status",
            attempt=send.identity,
            elapsed=send.elapsed_ns,
            failure=failure,
        )
    return gap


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
    if (
        (raw := readings.get(Stage.RAW))
        and raw.failure
        and work.terminal != "complete"
        and not any(a.spec.stage == REVIEW.stage for a in work.attempts)
    ):
        return Trace.collect(key=key, expected=EXPECTED, readings=readings, stopped=Stage.RAW)
    gap = _reviews(work, script, readings)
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


async def exercise(*, workspace: Path, arm: Arm, mode: Mode, order: int | None = None) -> Result:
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
        order=order if order is not None else (1 if arm == "open" else 2),
        work="cold",
    )
    work = Work(
        arm=arm,
        conditions=conditions,
        attempts=tuple(recorder.attempts),
        transport_identities=tuple(
            f"{n}/{fingerprint(envelope(r).encode())}" for n, r in enumerate(script.arrivals, 1)
        ),
        transport_endpoints=tuple(fingerprint(b"in-process") for _ in script.arrivals),
        effective_output_limits=None,
        cost_micro_usd=0,
        context_tokens=None,
        elapsed_ns=elapsed,
        terminal=status,
        reason=reason,
    )
    await asyncio.to_thread(
        Checkpoints.write_private,
        path=workspace / "attempts.json",
        payload=work.model_dump_json().encode(),
    )
    if terminal is not None:
        await asyncio.to_thread(
            Checkpoints.write_private,
            path=workspace / "terminal.json",
            payload=terminal.model_dump_json().encode(),
        )
    trace = await _trace(work=work, script=script, terminal=terminal, workspace=workspace)
    return Result(
        work=work,
        trace=trace,
        terminal=terminal,
        contract=(DRAFT, REVIEW, TARGETED) if arm == "open" else (DIRECT,),
    )
