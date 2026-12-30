"""Descriptive technical counts for the existing paired reader benchmark."""

import asyncio
import json
from dataclasses import dataclass, replace
from typing import Self

from pydantic import NonNegativeInt, model_validator

import domain_kernel as dk
from benchmarks.diagnostics.trace import Arm, Artifact, Text, fingerprint
from benchmarks.diagnostics.views import Link, View
from benchmarks.procurement_data import EvidenceKey, Target
from benchmarks.procurement_score import Anchor
from domain_kernel import evaluation as ev

ALT = ev.AlternativeId("witnessed-definitions")


class Reference(Artifact):
    """Private canonical observables and ordered consumer answers, including negatives."""

    targets: tuple[Target, ...]
    answers: tuple[Text, ...]

    @model_validator(mode="after")
    def check(self) -> Self:
        """Permit only the prespecified positive or clarification keys for this baseline."""
        if (
            not self.targets
            or not self.answers
            or len({t.id for t in self.targets}) != len(self.targets)
            or any(
                t.disposition not in ("required", "clarification")
                or not t.meaning.strip()
                or not t.evidence
                or any(
                    not e.quote.strip() or not e.source.strip() or not e.locator.strip()
                    for e in t.evidence
                )
                for t in self.targets
            )
        ):
            raise ValueError("Incomplete or ambiguous observable key")
        return self


class Count(Artifact):
    """Always store the observed integers. No fabricated zero for an undefined ratio."""

    hits: NonNegativeInt
    total: NonNegativeInt

    def rate(self) -> float | None:
        """Return the descriptive fraction for nonempty denominators."""
        return self.hits / self.total if self.total else None


class Snapshot(Artifact):
    """Count complete neutral outputs including unsupported and unassigned items."""

    stage: ev.Stage
    report: Text
    resolution: Count
    sufficient: Count
    recall: Count
    precision: Count
    evidence: Count
    abstention: Count
    unwarranted: NonNegativeInt
    unresolved: tuple[str, ...]

    def successful(self) -> bool:
        """Every applicable obligation must hold at this checkpoint."""
        return (
            not self.unresolved
            and not self.unwarranted
            and all(
                rate.hits == rate.total
                for rate in (self.recall, self.precision, self.evidence, self.abstention)
            )
        )


def _meaning(target: Target, link: Link, actual: str) -> bool:
    return (
        link.question == target.question
        and link.observable == target.id
        and link.value == target.meaning
        and link.quote == actual
        and (actual in (target.meaning, *target.alternatives) or link.equivalence_basis is not None)
    )


def _fact(target: Target) -> ev.Fact:
    return ev.Fact(subject=target.question, role=target.id, value=target.meaning)


@dataclass(frozen=True, slots=True, kw_only=True)
class Rubric:
    """Map the independent excerpt register, never a candidate's own evidence, to #88."""

    case: ev.PreparedCase
    key: ev.BoundExpectations
    guide: ev.Guide
    reference: Reference
    revision: str
    locations: dict[EvidenceKey, ev.Locator]
    targets: dict[str, Target]
    questions: dict[str, dk.QuestionId]
    unmapped: tuple[str, ...]

    @classmethod
    def bind(cls, reference: Reference, *, source: str) -> Self:
        """Pin a private excerpt index. Its line numbers are not original document offsets."""
        keys = tuple(dict.fromkeys(e for t in reference.targets for e in t.evidence))
        raw = "\n".join(json.dumps([source, k.source, k.locator, k.quote]) for k in keys).encode()
        pin = ev.SourcePin(
            source=dk.SourceId("excerpts"),
            revision=dk.SourceRevisionId("sha256:" + fingerprint(raw)),
        )
        questions = {t.question: dk.QuestionId(f"q{i}") for i, t in enumerate(reference.targets)}
        case = ev.EvaluationCase(
            id=ev.CaseId("case-" + reference.digest()),
            family=ev.FamilyId("source-" + source),
            ancestry=(),
            split=ev.Split.DEVELOPMENT,
            track=ev.Track.COMMON,
            sources=(
                ev.CaseSource(
                    pin=pin,
                    rights="Subject to the frozen register",
                    license="See source custody record",
                    permissions=("offline comparison",),
                ),
            ),
            parser=ev.Parser(),
            questions=tuple(ev.CaseQuestion(id=q, text=name) for name, q in questions.items()),
            context=(),
        )
        prepared = asyncio.run(case.prepare(bindings={pin: raw}))
        locations = {k: prepared.locate(pin=pin, line=i) for i, k in enumerate(keys, 1)}
        required = {t.id: t for t in reference.targets if t.disposition == "required"}
        concepts = {name for name, t in required.items() if t.kind == "concept"}
        targets = {
            name: t
            for name, t in required.items()
            if t.kind != "relationship" or (t.roles and set(t.roles) <= concepts)
        }
        observed = tuple(
            ev.Observable(
                id=ev.ObservableId(t.id),
                question=questions[t.question],
                meaning=t.meaning,
                model_role=t.id,
                source_role="excerpt",
                witnesses=(
                    ev.WitnessGroup(
                        id=ev.WitnessGroupId(t.id), members=tuple(locations[e] for e in t.evidence)
                    ),
                ),
            )
            for t in targets.values()
        )
        alternatives = (
            (
                ev.Alternative(
                    id=ALT,
                    slots=tuple(
                        ev.EmissionSlot(id=ev.SlotId(t.id), kind=dk.DefinitionKind(t.kind))
                        for t in targets.values()
                    ),
                    assignments=tuple(
                        ev.Assignment(observable=o.id, slot=ev.SlotId(o.id.value), role="meaning")
                        for o in observed
                    ),
                ),
            )
            if observed
            else ()
        )
        key = ev.Expectations(
            required=observed,
            alternatives=alternatives,
            probes=(),
            outcome=ev.Outcome.FACTS if observed else ev.Outcome.ABSTENTION,
            rubric=ev.Rubric(
                id=ev.RubricId("diagnostic-v4"),
                description="Compare witnessed meanings and excerpt groups.",
            ),
        ).bind(case=prepared)
        guide = ev.Guide(
            meanings=tuple(
                ev.Meaning(observable=ev.ObservableId(t.id), fact=_fact(t))
                for t in targets.values()
            ),
            links=tuple(
                ev.Link(
                    alternative=ALT,
                    slot=ev.SlotId(t.id),
                    source=ev.SlotId(t.roles[0]),
                    target=ev.SlotId(t.roles[1]),
                )
                for t in targets.values()
                if t.kind == "relationship" and t.roles
            ),
        )
        return cls(
            case=prepared,
            key=key,
            guide=guide,
            reference=reference,
            revision=source,
            locations=locations,
            targets=targets,
            questions=questions,
            unmapped=tuple(sorted(required.keys() - targets.keys())),
        )

    def locate(self, anchor: Anchor, *, target: Target | None) -> ev.Locator:
        """A wrong revision, locator or quotation is an issued but unresolved citation."""
        matches = [
            key
            for key in self.locations
            if anchor.revision.removeprefix("sha256:") == self.revision
            and key.source == anchor.source
            and key.locator == anchor.locator
            and key.quote in anchor.quote
        ]
        if len(matches) > 1 and target:
            # Compact citations can cover the full row. Match only a unique in-scope member.
            members = [k for k in matches if k in target.evidence]
            if len(members) == 1:
                return self.locations[members[0]]
        if len(matches) == 1:
            return self.locations[matches[0]]
        return replace(next(iter(self.locations.values())), line=len(self.locations) + 1)

    def observe(
        self, view: View, *, links: tuple[Link, ...], identity: str, stage: ev.Stage
    ) -> tuple[ev.Report, tuple[str, ...]]:
        """Keep occurrences distinct. Do not infer slots or endpoint roles from proposal titles."""
        items: list[ev.Emission] = []
        citations: list[ev.Citation] = []
        unresolved = list(self.unmapped)
        for i, p in enumerate(view.proposals, 1):
            marks = [m for m in links if m.position == i and m.kind == p.kind]
            matches = [
                t
                for t in self.targets.values()
                if t.kind == p.kind and any(_meaning(t, m, p.meaning) for m in marks)
            ]
            target = matches[0] if len(matches) == 1 else None
            if len(matches) > 1 or (not target and any(m.value != p.meaning for m in marks)):
                unresolved.append(p.id)
            refs: list[ev.Reference] = []
            for j, a in enumerate(p.evidence):
                citation = ev.Citation(id=f"c{i}-{j}", location=self.locate(a, target=target))
                citations.append(citation)
                refs.append(ev.Reference(citation=citation.id, role="excerpt"))
            fact = (
                _fact(target)
                if target
                else ev.Fact(subject="unmatched", role="extra", value=p.meaning)
            )
            items.append(
                ev.Emission(
                    id=p.id,
                    name=target.id if target else "extra-" + str(i),
                    kind=dk.DefinitionKind(p.kind),
                    question=self.questions[target.question] if target else None,
                    claims=(ev.Claim(part="meaning", fact=fact, citations=tuple(refs)),),
                    source=p.source,
                    target=p.target,
                )
            )
        observation = ev.Observation(
            blind_id=identity,
            input_digest=self.case.input.digest,
            stage=stage,
            delivery=ev.Delivery.DELIVERED,
            emissions=tuple(items),
            citations=tuple(citations),
            answers=tuple(
                ev.Answer(question=q, delivery=ev.Delivery.DELIVERED)
                for q in self.questions.values()
            ),
        )
        return self.score(observation), tuple(unresolved)

    def missing(self, identity: str) -> float | None:
        """A missing required delivery has zero recovery but no observed precision."""
        report = self.score(
            ev.Observation(
                blind_id=identity,
                input_digest=self.case.input.digest,
                stage=ev.Stage.PENDING,
                delivery=ev.Delivery.MISSING,
                emissions=(),
                usage=ev.Usage(failure="not delivered"),
            )
        )
        return None if self.unmapped else _count(report.recall).rate()

    def score(self, observation: ev.Observation) -> ev.Report:
        """Seal and score only the frozen projection, without consumer policy thresholds."""
        case = self.case.case
        identity = observation.blind_id
        seal = ev.Seal(
            manifest=self.key.manifest(case=self.case),
            family=case.family,
            track=case.track,
            split=case.split,
            scope=ev.Scope(profile="offline-excerpts", allowance="sealed", trial=identity),
            stage=observation.stage,
            blind_id=identity,
            output_digest=observation.digest,
            guide_digest=self.guide.digest,
            alternative=ALT if self.targets else None,
        )
        task = ev.ScoringTask(case=self.case, key=self.key, guide=self.guide, seal=seal)
        return ev.score(task=task, observation=observation)


def _count(*ratios: ev.Ratio) -> Count:
    if any(r.numerator is None or r.denominator is None for r in ratios):
        raise ValueError("Unavailable SDK measurement")
    return Count(
        hits=sum(r.numerator or 0 for r in ratios), total=sum(r.denominator or 0 for r in ratios)
    )


def checkpoint(
    view: View,
    *,
    links: tuple[Link, ...],
    rubric: Rubric,
    identity: str,
    stage: ev.Stage,
) -> Snapshot:
    """#89 owns semantic and support counts. Clarification wording stays a domain check."""
    report, unknown = rubric.observe(view, links=links, identity=identity, stage=stage)
    abstain = {t.id: t for t in rubric.reference.targets if t.disposition == "clarification"}
    justified = {
        (t.id, i)
        for t in abstain.values()
        for i, q in enumerate(view.clarifications, 1)
        if any(m.kind == "clarification" and m.position == i and _meaning(t, m, q) for m in links)
    }
    return Snapshot(
        stage=report.observation.stage,
        report=report.digest.value,
        recall=_count(report.recall),
        precision=_count(
            *(c.precision for c in report.units if isinstance(c.kind, dk.DefinitionKind))
        ),
        evidence=_count(report.evidence.support),
        resolution=_count(report.evidence.resolution),
        sufficient=_count(report.evidence.complete),
        abstention=Count(hits=len({name for name, _ in justified}), total=len(abstain)),
        unwarranted=len(view.clarifications) - len({i for _, i in justified}),
        unresolved=unknown,
    )


class Span(Artifact):
    """Observed range across assigned trials within a single family and profile."""

    low: float | None
    high: float | None
    unknown: int

    @classmethod
    def measure(cls, values: tuple[float | None, ...]) -> Self:
        """Count missing values against the full roster."""
        known = [x for x in values if x is not None]
        return cls(
            low=min(known, default=None),
            high=max(known, default=None),
            unknown=len(values) - len(known),
        )


class Series(Artifact):
    """Retain the raw scores on each finding and report repeat dispersion separately."""

    family: str
    arm: Arm
    category: Text
    successes: Count
    completed: Count
    metrics: dict[str, Span]


class Pair(Artifact):
    """Direct minus compact, with nulls for unavailable pairs."""

    family: str
    trial: int
    difference: dict[str, float | None]
