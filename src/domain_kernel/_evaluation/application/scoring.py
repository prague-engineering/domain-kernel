"""Pure scoring. No filesystem, reader, provider or grant calls."""

from dataclasses import dataclass, field
from typing import Literal

from domain_kernel._evaluation.application.cases import Split
from domain_kernel._evaluation.application.judging import DecisionSet
from domain_kernel._evaluation.application.tasks import ScoringTask, Seal
from domain_kernel._evaluation.domain.alignment import Alignment
from domain_kernel._evaluation.domain.alternatives import Delivery
from domain_kernel._evaluation.domain.codec import Artifact, canonical, check
from domain_kernel._evaluation.domain.decisions import Finding, Purpose
from domain_kernel._evaluation.domain.identifiers import ObservableId
from domain_kernel._evaluation.domain.observables import Selection, Severity
from domain_kernel._evaluation.domain.observations import DetailKind, Fact, Kind, Observation
from domain_kernel._evaluation.domain.policy import Policy, PolicyInputs, Verdict
from domain_kernel._evaluation.domain.probes import evaluate
from domain_kernel._evaluation.domain.questions import Questions, assign_questions, questions
from domain_kernel._evaluation.domain.results import (
    Counts,
    Error,
    EvidenceCounts,
    IssueOrigin,
    ProbeResult,
    Ratio,
    ScoringIssue,
    unknown,
)
from domain_kernel._evaluation.domain.support import Proof, resolve
from domain_kernel.discovery.domain.identifiers.question_id import QuestionId
from domain_kernel.modeling.domain.enums.definition_kind import DefinitionKind
from domain_kernel.shared.identifiers.content_hash import ContentHash


@dataclass(frozen=True, slots=True, kw_only=True)
class Report(Artifact):
    """The original inventory, assigned denominator, support, integrity and recovered facts."""

    seal: Seal
    observation: Observation
    recall: Ratio
    recovered: tuple[ObservableId, ...]
    missed: tuple[ObservableId, ...]
    supported: tuple[Fact, ...] | None
    units: tuple[Counts, ...]
    probes: tuple[ProbeResult, ...]
    issues: tuple[ScoringIssue, ...]
    evidence: EvidenceCounts
    questions: Questions
    question_ids: tuple[QuestionId, ...]
    critical_missed: tuple[ObservableId, ...]
    complete: bool
    unresolved: bool
    policy: Policy | None
    verdict: Verdict | None
    judgment_digest: ContentHash | None
    previous: ContentHash | None
    excluded: tuple[str, ...]
    format: Literal["evaluation.report.v1"] = field(default="evaluation.report.v1", init=False)

    def __post_init__(self) -> None:
        _ = check(record=self)
        if (
            self.seal.output_digest,
            self.seal.blind_id,
            self.seal.stage,
            self.seal.manifest.input_digest,
        ) != (
            self.observation.digest,
            self.observation.blind_id,
            self.observation.stage,
            self.observation.input_digest,
        ):
            raise ValueError("Invalid report seal")
        if self.seal.policy_digest != (self.policy.digest if self.policy else None):
            raise ValueError("Invalid report policy digest")
        inputs = PolicyInputs(
            recall=self.recall,
            units=self.units,
            evidence=self.evidence,
            probes=self.probes,
            issues=self.issues,
            unresolved=self.unresolved,
        )
        if inputs.decide(policy=self.policy) != self.verdict:
            raise ValueError("Verdict does not match policy")

    def counts(self, *, kind: Kind) -> Counts:
        """Return the requested structural row, including empty kinds."""
        return next(row for row in self.units if row.kind is kind)


def _apply(
    *, alignment: Alignment, seal: Seal, record: DecisionSet | None, blind: bool
) -> tuple[bool, bool]:
    findings = record.findings() if record else {}
    pending = not findings and (bool(seal.reviews) or seal.split == Split.PROTECTED)
    mappings = [r for r in seal.reviews if r.purpose == Purpose.MAPPING]
    approved = (bool(mappings) or not blind) and all(
        findings.get(r.id) == Finding.ACCEPT for r in mappings
    )
    decided: set[ObservableId] = set()
    for review in seal.reviews:
        verdict = findings.get(review.id, Finding.UNRESOLVED)
        if verdict == Finding.UNRESOLVED:
            pending = True
        if verdict == Finding.REJECT:
            alignment.issues.append(
                ScoringIssue(
                    origin=IssueOrigin.REVIEW, item=review.id, error=Error.REJECTED, critical=True
                )
            )
            if review.observable:
                alignment.rejected.add(review.observable)
        if review.observable and review.group:
            decided.add(review.observable)
            alignment.groups[review.observable] = review.group
    ambiguous = any(o.ambiguities and o.id not in decided for o in alignment.required)
    return pending or ambiguous, approved


def measure(
    *,
    task: ScoringTask,
    observation: Observation,
    record: DecisionSet | None,
    previous: Report | None,
    policy: Policy | None,
) -> Report:
    """Measure a saved, sealed observation against one approved private assignment."""
    seal = _validate(
        task=task, observation=observation, record=record, previous=previous, policy=policy
    )
    key = task.key.expectations
    mapped = task.alternative is not None or not key.required
    resolved = resolve(
        observation=observation,
        inputs=task.case.input,
        pins=[s.pin for s in task.case.case.sources],
    )
    alignment = Alignment(
        alternative=task.alternative,
        required=key.required,
        guide=task.guide,
        proof=Proof(resolved=resolved),
    )
    blind = key.rubric.selection == Selection.BLIND_ADJUDICATION
    unresolved, approved = _apply(alignment=alignment, seal=seal, record=record, blind=blind)
    mapped = mapped and approved
    if mapped:
        alignment.evaluate(items=observation.emissions)
        assign_questions(
            alignment=alignment,
            output=observation,
            assigned={q.id for q in task.case.case.questions},
        )
    decisions, critical = _counts(
        task=task,
        observation=observation,
        alignment=alignment,
        mapped=mapped,
        unresolved=unresolved,
    )
    known = mapped and observation.delivery != Delivery.MISSING
    recovered = alignment.recovered()
    supported = {
        m.fact for m in task.guide.meanings if m.observable in recovered
    } | alignment.additional
    return Report(
        seal=seal,
        observation=observation,
        recall=decisions.recall,
        recovered=tuple(o.id for o in key.required if o.id in recovered),
        missed=tuple(
            o.id
            for o in key.required
            if o.id not in recovered and decisions.recall.denominator is not None
        ),
        supported=tuple(sorted(supported, key=lambda f: canonical(record=f))) if known else None,
        units=decisions.units,
        probes=decisions.probes,
        issues=decisions.issues,
        evidence=decisions.evidence,
        policy=policy,
        verdict=decisions.decide(policy=policy),
        question_ids=tuple(q.id for q in task.case.case.questions),
        critical_missed=critical,
        questions=questions(
            alignment=alignment,
            output=observation,
            assigned={q.id for q in task.case.case.questions},
            measured=decisions.recall.denominator is not None,
        ),
        complete=bool(
            known
            and not decisions.unresolved
            and not any(i.critical for i in alignment.issues)
            and len(recovered) == len(key.required)
            and (
                task.alternative is None
                or len(task.alternative.slots)
                == len(alignment.good.intersection(s.id.value for s in task.alternative.slots))
            )
            and all(p.passed for p in decisions.probes)
        ),
        unresolved=decisions.unresolved,
        judgment_digest=record.digest if record else None,
        previous=previous.digest if previous else None,
        excluded=tuple(alignment.excluded),
    )


def _abstained(*, task: ScoringTask, output: Observation) -> bool:
    return output.delivery == Delivery.ABSTAINED or (
        len(output.answers) == len(task.case.case.questions)
        and all(a.delivery == Delivery.ABSTAINED for a in output.answers)
    )


def _counts(
    *,
    task: ScoringTask,
    observation: Observation,
    alignment: Alignment,
    mapped: bool,
    unresolved: bool,
) -> tuple[PolicyInputs, tuple[ObservableId, ...]]:
    seal = task.seal
    if seal is None:
        raise ValueError("Missing assignment seal")
    key = task.key.expectations
    available = observation.delivery != Delivery.MISSING
    measured = available or seal.scope.required
    recovered = alignment.recovered()
    probes = tuple(
        evaluate(probe=p, alignment=alignment, output=observation, known=available and mapped)
        for p in key.probes
    )
    if available and not key.required and not _abstained(task=task, output=observation):
        alignment.issues.append(
            ScoringIssue(
                origin=IssueOrigin.DELIVERY,
                item=seal.blind_id,
                error=Error.COUNTEREXAMPLE,
                critical=True,
            )
        )
    if not available and measured:
        alignment.issues.append(
            ScoringIssue(
                origin=IssueOrigin.DELIVERY, item=seal.blind_id, error=Error.MISSING, critical=True
            )
        )
    recall = (
        Ratio(numerator=len(recovered), denominator=len(key.required))
        if measured and (mapped or not available)
        else unknown(reason="unavailable mapping or stage")
    )
    critical = tuple(
        o.id
        for o in key.required
        if o.id not in recovered and o.severity == Severity.ERROR and recall.denominator is not None
    )
    alignment.issues.extend(
        ScoringIssue(
            origin=IssueOrigin.OBSERVABLE, item=o.value, error=Error.MISSING, critical=True
        )
        for o in critical
    )
    decisions = PolicyInputs(
        recall=recall,
        unresolved=unresolved or not mapped,
        units=tuple(
            alignment.counts(
                kind=kind, available=available and mapped, measured=measured and mapped
            )
            for kind in (*DefinitionKind, *DetailKind)
        ),
        probes=probes,
        issues=tuple(alignment.issues),
        evidence=alignment.proof.report(
            required=key.required,
            observation=observation,
            available=available and mapped,
            excluded=alignment.excluded,
        ),
    )
    return decisions, critical


def _validate(
    *,
    task: ScoringTask,
    observation: Observation,
    record: DecisionSet | None,
    previous: Report | None,
    policy: Policy | None,
) -> Seal:
    seal = task.verify(observation=observation)
    if record and record.seal != seal:
        raise ValueError("Mismatched judgment assignment")
    if (
        record
        and record.parent_digest
        and (not previous or previous.judgment_digest != record.parent_digest)
    ):
        raise ValueError("Supply the report for the exact parent judgment")
    if previous and (
        previous.seal.output_digest != seal.output_digest or previous.seal.blind_id != seal.blind_id
    ):
        raise ValueError("Cannot link a different observation")
    if (policy.digest if policy else None) != seal.policy_digest:
        raise ValueError("Unapproved policy")
    if (
        previous
        and previous.seal.policy_digest != seal.policy_digest
        and Split.PROTECTED in (seal.split, previous.seal.split)
    ):
        raise ValueError("Cannot change a protected policy")
    return seal
