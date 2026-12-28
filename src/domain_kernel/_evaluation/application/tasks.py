"""Bind private grading assets and host-pinned assignments before interpreting output."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from domain_kernel._evaluation.application.cases import PreparedCase, Split, Track
from domain_kernel._evaluation.application.expectations import BoundExpectations, ScoringManifest
from domain_kernel._evaluation.domain.alternatives import Alternative
from domain_kernel._evaluation.domain.codec import Artifact, check, unique
from domain_kernel._evaluation.domain.decisions import Purpose, Review
from domain_kernel._evaluation.domain.grading import Guide
from domain_kernel._evaluation.domain.identifiers import AlternativeId, FamilyId
from domain_kernel._evaluation.domain.observables import ProbeKind
from domain_kernel._evaluation.domain.observations import Observation, Stage, labels
from domain_kernel.modeling.domain.enums.definition_kind import DefinitionKind
from domain_kernel.shared.identifiers.content_hash import ContentHash


@dataclass(frozen=True, slots=True, kw_only=True)
class Scope:
    """Pairing identity and trial provenance outside the reader payload."""

    profile: str
    allowance: str
    trial: str
    replay_of: str | None = None
    required: bool = True

    def __post_init__(self) -> None:
        _ = check(record=self)
        labels(self.profile, self.allowance, self.trial)
        if self.replay_of is not None:
            labels(self.replay_of)
            if self.replay_of == self.trial:
                raise ValueError("Replay needs its own identity")


@dataclass(frozen=True, slots=True, kw_only=True)
class Seal(Artifact):
    """Trusted blind assignment, retained separately from the reader's saved observation."""

    manifest: ScoringManifest
    family: FamilyId
    track: Track
    split: Split
    scope: Scope
    stage: Stage
    blind_id: str
    output_digest: ContentHash
    guide_digest: ContentHash
    alternative: AlternativeId | None
    policy_digest: ContentHash | None = None
    reviews: Sequence[Review] = ()
    scorer: Literal["evaluation.score.v1"] = field(default="evaluation.score.v1", init=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "reviews", unique(items=self.reviews, kind=Review, key=lambda r: r.id)
        )
        _ = self.serialize()
        labels(self.blind_id)


@dataclass(frozen=True, slots=True, kw_only=True)
class ScoringTask:
    """Inputs held by the custodian. Explicitly refuse absent or stale seals."""

    case: PreparedCase
    key: BoundExpectations
    guide: Guide
    seal: Seal | None

    def __post_init__(self) -> None:
        seal = self.seal
        if seal is None:
            raise ValueError("Missing assignment seal")
        if seal.guide_digest != self.guide.digest:
            raise ValueError("Unapproved guide")
        case = self.case.case
        if seal.manifest != self.key.manifest(case=self.case) or (
            seal.family,
            seal.track,
            seal.split,
        ) != (case.family, case.track, case.split):
            raise ValueError("Stale case or key binding")
        key = self.key.expectations
        if seal.alternative is not None and self.alternative is None:
            raise ValueError("Unknown alternative")
        meanings = {m.observable: m.fact for m in self.guide.meanings}
        if meanings.keys() != {o.id for o in key.required}:
            raise ValueError("Incomplete meaning inventory")
        for o in key.required:
            fact = meanings[o.id]
            if (fact.role, fact.value, fact.qualifications) != (
                o.model_role,
                o.meaning,
                o.qualifications,
            ):
                raise ValueError("Incompatible meaning")
        rules = {
            (a.id, s.id) for a in key.alternatives for s in a.slots if s.kind == DefinitionKind.RULE
        }
        details = {(d.alternative, d.slot) for d in self.guide.details}
        if len(details) != len(self.guide.details) or not rules.issuperset(details):
            raise ValueError("Classify only declared rule slots, once each")
        self._check_links()
        self._check_evidence()
        self._check_probes()
        self._check_reviews(seal=seal)

    def _check_reviews(self, *, seal: Seal) -> None:
        if len({r.observable for r in seal.reviews}) != len(seal.reviews):
            raise ValueError("Duplicate review target")
        for review in seal.reviews:
            if seal.policy_digest is not None and review.purpose == Purpose.ROUTINE:
                raise ValueError("Policy-sensitive decisions require independent first judgments")
            if review.observable is None:
                if (
                    review.group is not None
                    or (self.key.expectations.required and review.purpose != Purpose.MAPPING)
                    or self.case.locate(pin=review.source.pin, line=review.source.line)
                    != review.source
                ):
                    raise ValueError("Invalid case-level decision")
                continue
            fact = next(
                (o for o in self.key.expectations.required if o.id == review.observable), None
            )
            if not fact or not any(
                g.id == review.group and review.source in g.members for g in fact.witnesses
            ):
                raise ValueError("Decision references unknown evidence")
            if fact.ambiguities and review.purpose == Purpose.ROUTINE:
                raise ValueError("Ambiguous decisions require independent first judgments")

    def _check_links(self) -> None:
        key = self.key.expectations
        slots = {s.id.value for a in key.alternatives for s in a.slots}
        names = [link.inverse for link in self.guide.links if link.inverse is not None]
        extras = [e.name for e in self.guide.extras]
        if (
            slots.intersection(names + extras)
            or set(extras).intersection(names)
            or (slots | set(names + extras)).intersection(self.guide.out_of_profile)
        ):
            raise ValueError("Overlapping emission names")
        required = {
            (a.id, s.id)
            for a in key.alternatives
            for s in a.slots
            if s.kind is DefinitionKind.RELATIONSHIP and s.body is None
        }
        links = {(link.alternative, link.slot) for link in self.guide.links}
        if links != required or len(links) != len(self.guide.links):
            raise ValueError("Supply each untyped relationship direction once")
        for a in key.alternatives:
            ids = {s.id for s in a.slots if s.kind is DefinitionKind.CONCEPT}
            directions = [link for link in self.guide.links if link.alternative == a.id]
            inverses = [link.inverse for link in directions if link.inverse]
            if len(set(inverses)) != len(inverses) or any(
                link.source not in ids or link.target not in ids for link in directions
            ):
                raise ValueError("Invalid link endpoints or inverse")

    def _check_evidence(self) -> None:
        questions = {q.id for q in self.case.case.questions}
        guide = self.guide
        if not questions.issuperset(guide.unanswerable):
            raise ValueError("Unknown question")
        for extra in guide.extras:
            o = extra.evidence
            if o.question not in questions or (o.meaning, o.model_role, o.qualifications) != (
                extra.fact.value,
                extra.fact.role,
                extra.fact.qualifications,
            ):
                raise ValueError("Invalid extra")
            for group in o.witnesses:
                for witness in group.members:
                    if self.case.locate(pin=witness.pin, line=witness.line) != witness:
                        raise ValueError("Invalid extra witness")
        for conflict in guide.conflicts:
            if conflict.question not in questions or any(
                self.case.locate(pin=w.pin, line=w.line) != w
                for w in (conflict.first, conflict.second)
            ):
                raise ValueError("Invalid conflict")

    def _check_probes(self) -> None:
        guide = self.guide
        negative = {
            p.id for p in self.key.expectations.probes if p.kind == ProbeKind.FORBID_ASSERTION
        }
        if any(rule.probe not in negative for rule in guide.prohibitions):
            raise ValueError("Unknown prohibition")
        bounds = {
            p.id for p in self.key.expectations.probes if p.kind is ProbeKind.FORBID_CARDINALITY
        }
        if any(b.probe not in bounds for b in guide.bounds):
            raise ValueError("Unknown cardinality probe")

    @property
    def alternative(self) -> Alternative | None:
        """Return the sole declared assignment, or an unresolved or negative case."""
        return next(
            (
                a
                for a in self.key.expectations.alternatives
                if self.seal and a.id == self.seal.alternative
            ),
            None,
        )

    def verify(self, *, observation: Observation) -> Seal:
        """Recompute the digest before interpreting any saved fields."""
        seal = self.seal
        if seal is None or (
            seal.output_digest,
            seal.blind_id,
            seal.stage,
            seal.manifest.input_digest,
        ) != (
            observation.digest,
            observation.blind_id,
            observation.stage,
            observation.input_digest,
        ):
            raise ValueError("Observation seal mismatch")
        if not {q.id for q in self.case.case.questions}.issuperset(
            a.question for a in observation.answers
        ):
            raise ValueError("Unknown answer question")
        return seal
