"""Join a real scripted SDK path to an explicitly fictitious incomplete assignment."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from benchmarks.diagnostics.freight import (
    DIRECT,
    DRAFT,
    PARSED,
    PARSER,
    PROFILE,
    QUESTION,
    REVIEW,
    SOURCE,
    TARGETED,
)
from benchmarks.diagnostics.study import Methods, Study, Submission, Witness
from benchmarks.diagnostics.trace import Key, Reading, Stage, Trace, fingerprint
from benchmarks.diagnostics.views import Link, Outputs, View
from tests.support.diagnostic_records import observed_witness, simulated_study, simulated_submission

if TYPE_CHECKING:
    from benchmarks.diagnostics.parity import Material
    from benchmarks.diagnostics.reconstruction import Reconstruction
    from benchmarks.diagnostics.recording import Work
    from benchmarks.procurement_score import Blind

ESTIMATE = "Freight estimate USD 80"
CHARGE = "Final freight charge USD 95"
FACTS = {"estimate": ESTIMATE, "charge distinction": CHARGE}


def freight_study(material: Material) -> Study:
    """Fix the expected roles and the critical charge omission before the scripted send."""
    base = simulated_study()
    probes = tuple(
        (QUESTION.id, label, fingerprint(json.dumps((text,)).encode()))
        for label, text in FACTS.items()
    )
    methods = Methods(
        materials=(material,),
        items=tuple(
            m.model_copy(
                update={
                    "probes": probes,
                    "variant": material.variant,
                    "stages": (DRAFT, REVIEW, TARGETED) if m.arm == "open" else (DIRECT,),
                }
            )
            for m in base.methods.items
        ),
    )
    fixture = base.register.entries[0].model_copy(
        update={
            "family": "freight",
            "variant": material.variant,
            "expectations": methods.items[0].expectation_pin(),
            "source": SOURCE,
            "parser": PARSER,
            "capture": PARSED,
            "questions": material.question_pin(),
            "inputs": material.digest(),
        }
    )
    register = base.register.model_copy(update={"entries": (fixture,)})
    tasks = tuple(
        task.model_copy(
            update={
                "variant": material.variant,
                "profile": PROFILE.name
                if task.profile == base.plan.profiles[0].name
                else base.plan.profiles[0].name,
            }
        )
        for task in base.plan.tasks
    )
    plan = base.plan.model_copy(
        update={
            "tasks": tasks,
            "profiles": (PROFILE, base.plan.profiles[0]),
            "schema_meaning": PARSED,
            "methods": methods.digest(),
            "register_digest": register.plan_digest(),
        }
    )
    records = tuple(r.model_copy(update={"plan": plan.digest()}) for r in base.approvals)
    host = base.authority.model_copy(
        update={
            "released": records,
            "m11_protocol": plan.digest(),
            "m06_register": register.digest(),
        }
    )
    study = Study(plan=plan, authority=host, approvals=records, register=register, methods=methods)
    study.preflight(at=4)
    return study


def _findings(study: Study, work: Work) -> tuple[Trace, ...]:
    """Record the two literal meanings, with no readings for unobserved internals."""
    task = study.plan.tasks[0]
    draft, edit = work.attempts
    traces: list[Trace] = []
    for label, text in FACTS.items():
        key = Key(
            family="freight",
            variant=task.variant,
            source=SOURCE,
            parser=PARSER,
            capture=PARSED,
            question=QUESTION.id,
            arm="open",
            profile=PROFILE.name,
            run=task.blind_id,
            observable=label,
            origin="synthetic",
        )
        term = Reading(value=(text,), evidence="source cell", elapsed_ns=None)
        seen = Reading(
            value=(ESTIMATE,) if text == ESTIMATE else (), evidence="estimate only", elapsed_ns=None
        )
        traces.append(
            Trace.collect(
                key=key,
                expected=(text,),
                readings={
                    Stage.ORIGINAL: term,
                    Stage.RAW: seen.model_copy(update={"receipt": draft.identity}),
                    Stage.AUTOMATED: Reading(
                        value=(),
                        evidence="failed check",
                        failure=edit.status,
                        receipt=edit.identity,
                        elapsed_ns=edit.elapsed_ns,
                    ),
                    Stage.RECONCILED: seen,
                },
            )
        )
    return tuple(traces)


def check_freight_veto(*, study: Study, work: Work, original: Blind, proof: Reconstruction) -> None:
    """An incomplete task has no successful time. The charge is still missing."""
    control = simulated_study()
    template = simulated_submission(control.plan.tasks[0], 1)
    witness = observed_witness(control, template)
    outputs = Outputs(handoff=View.from_blind(original), reviewed=None, reopened=None)
    row = template.model_copy(
        update={"traces": _findings(study, work), "outputs": outputs, "work": work, "clock": None}
    )
    row = row.model_copy(update={"output_digest": row.packet().digest()})
    votes = tuple(
        v.model_copy(
            update={
                "output_digest": row.evidence_digest(),
                "assessment": v.assessment.model_copy(update={"omitted": ("charge distinction",)}),
                "rationale": "Only the estimate survived.",
            }
        )
        for v in row.initial
    )
    row = Submission.model_validate_json(
        row.model_copy(update={"initial": votes}).model_dump_json()
    )
    links = tuple(
        Link(
            question=QUESTION.id,
            observable="estimate",
            stage=stage,
            value=ESTIMATE,
            quote=ESTIMATE,
            kind="concept",
            position=1,
        )
        for stage in (Stage.RAW, Stage.RECONCILED)
    )
    host = witness.model_copy(
        update={
            "checked": votes[0].assessment,
            "plan": study.plan.digest(),
            "handoff_ns": None,
            "effective_limits": PROFILE.limits,
            "inputs": study.register.entries[0].inputs,
            "reconstruction": proof,
            "links": links,
            "edits": (),
            "submission": row.digest(),
            "packet": row.output_digest,
        }
    )
    report = study.reconcile(
        (row,), witnesses=(Witness.model_validate_json(host.model_dump_json()),)
    )[0]
    assert (
        report.compact.vetoed
        == report.compact.failures
        == report.compact.missing
        == (row.blind_id,)
    )
    assert report.compact.all_successful is False
    assert not report.compact.usable
    assert "incomplete pairs" in report.limitations
    assert "incomplete SDK reconstruction" in report.findings[0].limitations
