"""Script a fictitious ledger and independent expectations, without model or approval access."""

import json

from benchmarks.diagnostics.grading import Assessment, Clock, Vote
from benchmarks.diagnostics.metrics import Reference
from benchmarks.diagnostics.observations import EditMark
from benchmarks.diagnostics.parity import Material, Passage, Question, Role
from benchmarks.diagnostics.protocol import Task
from benchmarks.diagnostics.reconstruction import Reconstruction
from benchmarks.diagnostics.recording import Attempt, Conditions, Specification, Work
from benchmarks.diagnostics.study import Method, Methods, Study, Submission, Witness
from benchmarks.diagnostics.trace import Key, Reading, Stage, Trace, fingerprint
from benchmarks.diagnostics.views import Link, Outputs, View
from benchmarks.procurement_score import Anchor, Blind, Proposal
from tests.support.diagnostic import PIN, authority, plan, register

DRAFT = "schema-compact-draft"
DIRECT = "procurement_direct"
MATERIAL = Material(
    variant="one",
    purpose="check charges",
    as_of="2026-01-01",
    questions=(Question(id="question", text="When is the amount due?"),),
    roles=(
        Role(
            role="observed_practice",
            publisher="store",
            effective_from=None,
            effective_until=None,
            supersedes=None,
        ),
    ),
    passages=(
        Passage(
            parsed=fingerprint(b"due by Friday"),
            issued=fingerprint(b"[E1.1] due by Friday"),
            citations=fingerprint(b'{"evidence": [{"locator": "cell A1"}], "is_table": false}'),
        ),
    ),
)


FACTS = {"holiday exception": "defer", "minor note": "record the date"}


def _concepts(missing: str | None) -> list[dict[str, object]]:
    return [
        {
            "name": name.split()[0],
            "display_name": name,
            "meaning": value,
            "witnesses": ["E1.1"],
            "question_ids": ["question"],
            "modality": "descriptive",
            "qualifiers": [],
            "applicability": "payment",
        }
        for name, value in FACTS.items()
        if name != missing
    ]


def _reply(*, direct: bool, repair: bool, missing: str | None, gap: bool) -> str:
    if direct:
        return json.dumps(
            {
                "proposals": [
                    {
                        "id": name.split()[0],
                        "title": name,
                        "meaning": value,
                        "kind": "concept",
                        "source": None,
                        "target": None,
                        "conditions": [],
                        "rule": None,
                        "evidence": [{"citation": 1, "quote": "due by Friday"}],
                    }
                    for name, value in FACTS.items()
                    if name != missing
                ],
                "clarifications": [],
            }
        )
    if not repair:
        return json.dumps(
            {
                "concepts": _concepts(missing),
                "questions": [],
                "relationships": [],
                "unresolved_facets": [],
            }
        )
    return json.dumps(
        {
            "drop": [],
            "upsert": {"concepts": [], "relationships": [], "questions": []},
            "checks": [
                {
                    "facet_id": 1,
                    "example": "due by Friday",
                    "contrast": None,
                    "status": "missing_model" if gap else "supported",
                    "concepts": [c["name"] for c in _concepts(missing)],
                    "links": [],
                    "witnesses": ["E1.1"],
                    "reason": "observed",
                }
            ],
            "label_edits": [],
            "label_flags": [],
        }
    )


def scripted_attempt(
    stage: str, position: int, *, missing: str | None = None, gap: bool = False
) -> Attempt:
    repair = stage in ("whole-graph", "targeted")
    direct = stage == DIRECT
    context: dict[str, object] = {
        "purpose": "check charges",
        "as_of": "2026-01-01",
        "source_context": [{"role": "observed_practice", "publisher": "store"}],
    }
    if not direct:
        context.update({"attempt": 1, "question_scope": {"question": "When is the amount due?"}})
    if not repair:
        context["competency_questions"] = [{"id": "question", "text": "When is the amount due?"}]
    else:
        context["draft"] = {
            "concepts": [{**c, "outside_window_witnesses": 0} for c in _concepts(missing)],
            "relationships": [],
            "questions": [],
        }
        context["review_pass"] = stage
        context["question_targets"] = [
            {"facet_id": 1, "question_id": "question", "text": "When is the amount due?"}
        ]
    if stage == "targeted":
        context["grounded_gaps"] = [
            {
                "question_id": "question",
                "facet": "When is the amount due?",
                "status": "missing_model",
            }
        ]
    if stage == DRAFT:
        context["original_passages"] = [1]
    payload = json.dumps(
        {
            "request_id": stage,
            "provider_stage": "schema-compact-repair" if repair else stage,
            "context_json": json.dumps(context),
            "timeout_seconds": 600.0,
            "response_schema_json": "{}",
            "instructions": "answer",
            "discovery_output_bytes": None if direct else 524288,
            "inputs": [
                {
                    "evidence": [{"locator": "cell A1"}],
                    "is_table": False,
                    "text": "due by Friday" if direct else "[E1.1] due by Friday",
                }
            ],
        }
    )
    raw = _reply(direct=direct, repair=repair, missing=missing, gap=gap)
    return Attempt(
        sequence=position,
        request_id=stage,
        sdk_attempt=None if direct else 1,
        request_bytes=payload,
        spec=Specification.from_payload(payload),
        stage=stage,
        elapsed_ns=1,
        status="returned",
        raw=raw,
        model="model/a",
        endpoint_digest=fingerprint(b"example.invalid"),
        provider_receipt=stage,
        input_tokens=0,
        output_tokens=0,
    )


def _sends(task: Task, *, targeted: bool, missing: str | None = None) -> tuple[Attempt, ...]:
    endpoint = next(p.endpoint for p in plan().profiles if p.name == task.profile)
    stages = (DIRECT,) if task.arm == "direct" else (DRAFT, "whole-graph")
    if task.arm == "open" and targeted:
        stages = (*stages, "targeted")
    return tuple(
        scripted_attempt(
            stage, i, missing=missing, gap=targeted and stage == "whole-graph"
        ).model_copy(update={"endpoint_digest": fingerprint(endpoint.encode())})
        for i, stage in enumerate(stages, 1)
    )


def _trace(
    task: Task,
    observable: str = "holiday exception",
    *,
    missing: str | None = None,
    targeted: bool = False,
) -> Trace:
    key = Key(
        family="mortgage",
        variant="one",
        source=PIN,
        parser=PIN,
        capture=PIN,
        question="question",
        arm=task.arm,
        profile=task.profile,
        run=task.blind_id,
        observable=observable,
        origin="synthetic",
    )
    absent: tuple[Stage, ...] = (
        (Stage.REPAIR,)
        if task.arm == "open"
        else (Stage.BINDING, Stage.ADMITTED, Stage.RECONCILED, Stage.AUTOMATED, Stage.REPAIR)
    )
    sends = _sends(task, targeted=targeted, missing=missing)
    receipts = {
        stage: send.identity
        for stage, send in zip((Stage.RAW, Stage.AUTOMATED, Stage.REPAIR), sends, strict=False)
    }
    if targeted and task.arm == "open":
        absent = ()
    readings = {
        stage: Reading(
            value=(FACTS[observable],),
            evidence="original term",
            elapsed_ns=1,
            receipt=receipts.get(stage),
        )
        for stage in Stage
        if stage not in absent
    }
    if missing == observable:
        for checkpoint in (
            Stage.RAW,
            Stage.CITED,
            Stage.BINDING,
            Stage.NORMALIZED,
            Stage.AUTOMATED,
            Stage.REPAIR,
            Stage.ADMITTED,
            Stage.RECONCILED,
        ):
            if checkpoint in readings:
                readings[checkpoint] = readings[checkpoint].model_copy(
                    update={"value": (), "evidence": "absent in automated output"}
                )
    return Trace.collect(
        key=key,
        expected=(FACTS[observable],),
        readings=readings,
        grounded_gap=targeted if task.arm == "open" else None,
    )


def simulated_study(*, reference: Reference | None = None) -> Study:
    host = authority()
    original = plan()
    methods = Methods(
        materials=(MATERIAL,),
        items=tuple(
            Method(
                variant="one",
                arm=task.arm,
                stages=tuple(send.spec for send in _sends(task, targeted=True)),
                required=tuple(send.stage for send in _sends(task, targeted=False)),
                negative_probes=PIN,
                reference=reference,
                kinds=("concept", "concept"),
                probes=tuple(
                    ("question", name, _trace(task, name).expected_digest())
                    for name in ("holiday exception", "minor note")
                ),
            )
            for task in original.tasks[:2]
        ),
    )
    fixture = (
        register()
        .entries[0]
        .model_copy(
            update={
                "expectations": methods.items[0].expectation_pin(),
                "questions": MATERIAL.question_pin(),
                "inputs": MATERIAL.digest(),
            }
        )
    )
    current = register().model_copy(update={"entries": (fixture,)})
    updated = original.model_copy(
        update={"methods": methods.digest(), "register_digest": current.plan_digest()}
    )
    release = tuple(
        approval.model_copy(update={"plan": updated.digest()}) for approval in host.released
    )
    return Study(
        plan=updated,
        authority=host.model_copy(
            update={
                "released": release,
                "m11_protocol": updated.digest(),
                "m06_register": current.digest(),
            }
        ),
        approvals=release,
        register=current,
        methods=methods,
    )


def simulated_submission(
    task: Task, order: int, *, missing: str | None = None, targeted: bool = False
) -> Submission:
    traces = tuple(
        _trace(task, name, missing=missing, targeted=targeted)
        for name in ("holiday exception", "minor note")
    )
    profile = next(profile for profile in plan().profiles if profile.name == task.profile)
    observed = Conditions(
        profile=profile,
        evidence=PIN,
        questions=MATERIAL.question_pin(),
        schema_meaning=PIN,
        retrieval=PIN,
        order=order,
        work="cold",
    )
    sends = _sends(task, targeted=targeted, missing=missing)
    work = Work(
        arm=task.arm,
        conditions=observed,
        attempts=sends,
        transport_identities=tuple(send.identity for send in sends),
        transport_endpoints=tuple(fingerprint(profile.endpoint.encode()) for _ in sends),
        effective_output_limits=(8192,) * len(sends),
        cost_micro_usd=0,
        context_tokens=42,
        elapsed_ns=len(sends),
        terminal="complete",
        reason="observed",
    )
    assessment = Assessment(
        omitted=(missing,) if missing else (),
        critical=(),
        integrity_regression=False,
        unsupported_consequential=False,
        reviewed_gaps=(),
        failed_probes=(),
        unsupported=(),
    )
    votes = tuple(
        Vote(
            reviewer=name,
            blind_id=task.blind_id,
            output_digest=PIN,
            sealed_at=25,
            arm_access_at=None,
            peer_access_at=None,
            assessment=assessment,
            rationale="supported",
        )
        for name in ("judge1", "judge2")
    )
    clock = Clock(setup_s=0, waiting_s=1, stop_s=4, end="complete")
    initial_view = View.from_blind(_reference(task, targeted=targeted, missing=missing).terminal)
    confirmed = View.from_blind(_reference(task, targeted=targeted, missing=None).terminal)
    row = Submission(
        outputs=Outputs(handoff=initial_view, reviewed=confirmed, reopened=confirmed),
        blind_id=task.blind_id,
        observed_at=4 * order + 6,
        output_digest=PIN,
        work=work,
        traces=traces,
        clock=clock,
        initial=(),
        resolution=None,
    )
    row = row.model_copy(update={"output_digest": row.packet().digest()})
    return row.model_copy(
        update={
            "initial": tuple(
                v.model_copy(update={"output_digest": row.evidence_digest()}) for v in votes
            )
        }
    )


def _reference(task: Task, *, targeted: bool, missing: str | None) -> Reconstruction:
    sends = _sends(task, targeted=targeted, missing=missing)
    return Reconstruction(
        arm=task.arm,
        exchanges=tuple(s.exchange() for s in sends),
        complete=True,
        terminal=Blind(
            id=task.blind_id,
            proposals=tuple(
                Proposal(
                    id=name.split()[0],
                    title=name,
                    kind="concept",
                    meaning=value,
                    evidence=(
                        Anchor(
                            source="shop", revision=PIN, locator="cell A1", quote="due by Friday"
                        ),
                    ),
                )
                for name, value in FACTS.items()
                if name != missing
            ),
        ),
    )


def _links(task: Task, row: Submission, missing: str | None) -> tuple[Link, ...]:
    handoff = Stage.RECONCILED if task.arm == "open" else Stage.NORMALIZED
    result: list[Link] = []
    for trace in row.traces:
        name = trace.key.observable
        for checkpoint in trace.rows:
            if (
                checkpoint.stage not in (Stage.RAW, handoff, Stage.REVIEWED, Stage.REOPENED)
                or checkpoint.state != "observed"
                or not checkpoint.reading
                or not checkpoint.reading.value
            ):
                continue
            if checkpoint.stage in (Stage.RAW, handoff):
                names = [k for k in FACTS if k != missing]
            else:
                view = (
                    row.outputs.reviewed
                    if checkpoint.stage == Stage.REVIEWED
                    else row.outputs.reopened
                )
                names = [item.title for item in view.proposals] if view else []
            if name in names:
                result.append(
                    Link(
                        question="question",
                        observable=name,
                        stage=checkpoint.stage,
                        value=FACTS[name],
                        quote=FACTS[name],
                        kind="concept",
                        position=names.index(name) + 1,
                    )
                )
    return tuple(result)


def observed_witness(study: Study, row: Submission) -> Witness:
    # Construct expected returns from the fixture script independently of recorded request bytes.
    task = next(t for t in study.plan.tasks + study.plan.reproduction if t.blind_id == row.blind_id)
    missing = next((a.observable for a in row.packet().answers if a.handoff == ()), None)
    targeted = any(t.grounded_gap is True for t in row.traces)
    return Witness(
        reconstruction=_reference(task, targeted=targeted, missing=missing),
        checked=Assessment(
            omitted=(missing,) if missing else (),
            critical=(),
            integrity_regression=False,
            unsupported_consequential=False,
            reviewed_gaps=(),
            failed_probes=(),
            unsupported=(),
        ),
        decision=row.resolution.digest() if row.resolution else None,
        attempt_ids=tuple(f"{task.blind_id}/{i}" for i, _ in enumerate(row.work.attempts)),
        links=_links(task, row, missing),
        edits=tuple(
            EditMark(
                question="question",
                observable=label,
                stage=Stage.AUTOMATED if a.stage == "whole-graph" else Stage.REPAIR,
                exchange=a.exchange(),
                before=() if label == missing else (value,),
                proposed=() if label == missing else (value,),
            )
            for label, value in FACTS.items()
            for a in _sends(task, targeted=targeted, missing=missing)
            if a.stage in ("whole-graph", "targeted")
        ),
        blind_id=row.blind_id,
        plan=study.plan.digest(),
        started_at=4 * row.work.conditions.order,
        handoff_ns=1_000_000_000,
        screened_at=23,
        quotations_match=True,
        stopped_at=4 * row.work.conditions.order + 4,
        effective_limits=row.work.conditions.profile.limits,
        task_and_tools=PIN,
        packet=row.packet().digest(),
        subject=PIN,
        build=PIN,
        inputs=MATERIAL.digest(),
        negative_probes=PIN,
        submission=row.digest(),
    )
