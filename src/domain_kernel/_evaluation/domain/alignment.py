"""Evaluate the full inventory against one selected mapping before any ratio is computed."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from domain_kernel._evaluation.domain.codec import canonical
from domain_kernel._evaluation.domain.observables import Severity
from domain_kernel._evaluation.domain.results import (
    Counts,
    Error,
    IssueOrigin,
    Ratio,
    ScoringIssue,
    unknown,
)
from domain_kernel._evaluation.domain.shapes import normalized_owner
from domain_kernel._evaluation.domain.structures import binds_local_parts, directions, mismatches
from domain_kernel.modeling.domain.enums.definition_kind import DefinitionKind

if TYPE_CHECKING:
    from collections.abc import Sequence

    from domain_kernel._evaluation.domain.alternatives import Alternative, Assignment, EmissionSlot
    from domain_kernel._evaluation.domain.grading import Guide, Meaning
    from domain_kernel._evaluation.domain.identifiers import ObservableId, WitnessGroupId
    from domain_kernel._evaluation.domain.observables import Observable
    from domain_kernel._evaluation.domain.observations import Claim, Emission, Fact, Kind
    from domain_kernel._evaluation.domain.structures import Direction
    from domain_kernel._evaluation.domain.support import Proof
    from domain_kernel.discovery.domain.identifiers.question_id import QuestionId


def _errors(*, actual: Fact, rule: Meaning) -> set[Error]:
    expected = rule.fact
    if actual == expected or actual in rule.synonyms:
        return set()
    errors: set[Error] = set()
    if actual.subject != expected.subject:
        errors.update((Error.WRONG_JOIN, Error.FALSE_SPLIT))
    if actual.role != expected.role:
        errors.add(Error.WRONG_ROLE)
    if actual.time != expected.time or (rule.date and actual.value != expected.value):
        errors.add(Error.WRONG_DATE)
    if actual.force != expected.force:
        errors.add(Error.WRONG_FORCE)
    if actual.exception != expected.exception or actual.qualifications != expected.qualifications:
        errors.add(Error.CHANGED_EXCEPTION)
    if actual.value != expected.value:
        errors.add(Error.CONTRADICTION)
    return errors


@dataclass(frozen=True, slots=True, kw_only=True)
class _Part:
    assignment: Assignment
    item: Emission
    claim: Claim


@dataclass(slots=True, kw_only=True)
class Alignment:
    """Short-lived state for one scoring call. No shared caches or judge callbacks."""

    alternative: Alternative | None
    required: Sequence[Observable]
    guide: Guide
    proof: Proof
    rejected: set[ObservableId] = field(default_factory=set)
    groups: dict[ObservableId, WitnessGroupId] = field(default_factory=dict)
    issues: list[ScoringIssue] = field(default_factory=list, init=False)
    observed: list[_Part] = field(default_factory=list, init=False)
    fulfilled: set[Assignment] = field(default_factory=set, init=False)
    good: set[str] = field(default_factory=set, init=False)
    additional: set[Fact] = field(default_factory=set, init=False)
    emitted: Counter[Kind] = field(default_factory=Counter, init=False)
    correct: Counter[Kind] = field(default_factory=Counter, init=False)
    excluded: list[str] = field(default_factory=list, init=False)
    names: dict[str, str] = field(default_factory=dict, init=False)
    edges: dict[str, Direction] = field(init=False)
    classified: dict[tuple[str, Claim], tuple[QuestionId, Fact]] = field(
        default_factory=dict, init=False
    )
    questions: dict[str, set[QuestionId]] = field(default_factory=dict, init=False)
    _candidates: dict[str, list[set[Assignment]]] = field(default_factory=dict, init=False)
    _detached: set[str] = field(default_factory=set, init=False)
    _seen: set[bytes] = field(default_factory=set, init=False)

    def __post_init__(self) -> None:
        self.edges = directions(alternative=self.alternative, guide=self.guide)

    def evaluate(self, *, items: Sequence[Emission]) -> None:
        """Check endpoints by observed IDs. Only an approved inverse exchanges roles."""
        alt = self.alternative
        slots = {s.id.value: s for s in alt.slots} if alt else {}
        concepts: dict[str, str] = {}
        owners: list[Emission] = []
        dependent: list[Emission] = []
        for item in sorted(items, key=lambda i: (i.kind == DefinitionKind.RELATIONSHIP, i.id)):
            if item.name in self.guide.out_of_profile:
                self.excluded.append(item.id)
            elif binds_local_parts(item=item):
                dependent.append(item)
            else:
                owners.append(item)

        # A rejected copy cannot lend local IDs to a different, supported occurrence.
        supported = self._batch(roots=owners, context=dependent, slots=slots, concepts=concepts)
        if dependent:
            _ = self._batch(roots=dependent, context=supported, slots=slots, concepts=concepts)
        self._resolve_slots()
        self._detached = {
            name
            for edge in self.edges.values()
            if edge.name in slots and edge.name not in self.good
            for name in (edge.source, edge.target)
            if name is not None
        }

    def _batch(
        self,
        *,
        roots: Sequence[Emission],
        context: Sequence[Emission],
        slots: dict[str, EmissionSlot],
        concepts: dict[str, str],
    ) -> list[Emission]:
        """Check each occurrence once, retaining complete supported copies for later bindings."""
        invalid = mismatches(roots=roots, context=context, slots=slots)
        supported: list[Emission] = []
        for item in roots:
            self.emitted[item.kind] += 1
            edge = self.edges.get(item.name)
            name = edge.name if edge else item.name
            self.names[item.id] = name
            slot = slots.get(name)
            valid = self._structure(item=item, slot=slot, invalid=item.id in invalid)
            if edge and not edge.matches(item=item, concepts=concepts):
                self.issues.append(
                    ScoringIssue(item=item.id, error=Error.WRONG_JOIN, critical=True)
                )
                valid = False
            accepted = (
                self._parts(item=item, slot=slot, valid=valid)
                if slot
                else self._extra(item=item, valid=valid)
            )
            if accepted:
                supported.append(item)
                if item.kind == DefinitionKind.CONCEPT:
                    concepts[item.id] = name
            self._record(item=item, name=name, accepted=accepted, joined=valid)
        return supported

    def _resolve_slots(self) -> None:
        """Never synthesize one role assignment out of incompatible partial copies."""
        for name, candidates in self._candidates.items():
            shared = candidates[0].union(*candidates[1:])
            if shared not in candidates:
                self.issues.append(
                    ScoringIssue(
                        origin=IssueOrigin.SLOT, item=name, error=Error.FALSE_SPLIT, critical=True
                    )
                )
                shared = candidates[0].intersection(*candidates[1:])
            self.fulfilled.update(shared)

    def _kind(self, slot: EmissionSlot) -> Kind:
        return next(
            (
                d.kind
                for d in self.guide.details
                if self.alternative and d.alternative == self.alternative.id and d.slot == slot.id
            ),
            slot.kind,
        )

    def _structure(self, *, item: Emission, slot: EmissionSlot | None, invalid: bool) -> bool:
        if slot and (
            self._kind(slot) != item.kind
            or invalid
            or (slot.body is not None and (not item.shape or item.shape.body is None))
        ):
            self.issues.append(ScoringIssue(item=item.id, error=Error.WRONG_SHAPE, critical=True))
            return False
        return True

    def _rule(self, assignment: Assignment) -> Meaning:
        return next(m for m in self.guide.meanings if m.observable == assignment.observable)

    def _parts(self, *, item: Emission, slot: EmissionSlot, valid: bool) -> bool:
        if not self.alternative:
            return False
        expected = {a for a in self.alternative.assignments if a.slot == slot.id}
        found: set[Assignment] = set()
        for claim in item.claims:
            choices = [p for p in expected if p.role == claim.part]
            part = next(
                (p for p in choices if not _errors(actual=claim.fact, rule=self._rule(p))), None
            )
            if part is None and choices:
                part = min(choices, key=lambda p: p.observable.value)
            if part is None:
                self._unmapped(item=item, claim=claim)
            elif self._assess(part=_Part(assignment=part, item=item, claim=claim), valid=valid):
                found.add(part)
        self._candidates.setdefault(slot.id.value, []).append(found)
        return valid and found == expected and len(found) == len(item.claims)

    def _assess(self, *, part: _Part, valid: bool) -> bool:
        rule = self._rule(part.assignment)
        original = part.claim
        if part.claim.fact in rule.synonyms:
            part = replace(part, claim=replace(part.claim, fact=rule.fact))
        self.observed.append(part)
        observable = part.assignment.observable
        expected = next(o for o in self.required if o.id == observable)
        self.questions.setdefault(part.item.id, set()).add(expected.question)
        self.classified[part.item.id, original] = expected.question, part.claim.fact
        errors = _errors(actual=part.claim.fact, rule=self._rule(part.assignment))
        if observable in self.rejected:
            errors.add(Error.REJECTED)
        supported = self.proof.assess(
            claim=part.claim,
            expected=expected if valid and not errors else None,
            group=self.groups.get(observable),
        )
        if not supported:
            errors.add(Error.UNSUPPORTED)
        for error in sorted(errors):
            self.issues.append(
                ScoringIssue(
                    item=part.item.id,
                    question=expected.question,
                    part=part.claim.part,
                    error=error,
                    critical=expected.severity is Severity.ERROR,
                )
            )
        return valid and not errors

    def _unmapped(self, *, item: Emission, claim: Claim) -> None:
        _ = self.proof.assess(claim=claim, expected=None)
        self.issues.append(
            ScoringIssue(item=item.id, part=claim.part, error=Error.UNSUPPORTED, critical=False)
        )

    def _extra(self, *, item: Emission, valid: bool) -> bool:
        for extra in self.guide.extras:
            if (item.name, item.kind) == (extra.name, extra.kind) and len(item.claims) == 1:
                self.questions[item.id] = {extra.evidence.question}
                claim = item.claims[0]
                self.classified[item.id, claim] = extra.evidence.question, claim.fact
                if (claim.part, claim.fact) == (extra.part, extra.fact):
                    if self.proof.assess(claim=claim, expected=extra.evidence if valid else None):
                        self.additional.add(extra.fact)
                        return True
                    self.issues.append(
                        ScoringIssue(item=item.id, error=Error.UNSUPPORTED, critical=False)
                    )
                    return False
        self.issues.append(ScoringIssue(item=item.id, error=Error.FABRICATION, critical=False))
        for claim in item.claims:
            self._unmapped(item=item, claim=claim)
        return False

    def _record(self, *, item: Emission, name: str, accepted: bool, joined: bool) -> None:
        # Occurrence IDs and citations do not distinguish two assertions.
        def meaning(claim: Claim) -> Fact:
            classified = self.classified.get((item.id, claim))
            return classified[1] if classified else claim.fact

        shape = item.shape.body if item.shape else None
        identity = canonical(
            record=_Identity(
                name=name,
                kind=item.kind.value,
                endpoints=() if joined else (item.source, item.target),
                bounds=(item.minimum, item.maximum),
                shape=canonical(record=normalized_owner(body=shape))
                if shape and not joined
                else None,
                parts=tuple(sorted((c.part, canonical(record=meaning(c))) for c in item.claims)),
            )
        )
        if identity in self._seen:
            self.issues.append(ScoringIssue(item=item.id, error=Error.DUPLICATE, critical=False))
        self._seen.add(identity)
        if accepted and name not in self.good:
            self.correct[item.kind] += 1
            self.good.add(name)

    def recovered(self) -> set[ObservableId]:
        """Every occurrence of a required role must be covered under the same assignment."""
        if not self.alternative:
            return set()
        missing = {a.observable for a in self.alternative.assignments if a not in self.fulfilled}
        missing.update(
            a.observable for a in self.alternative.assignments if a.slot.value in self._detached
        )
        return {o.id for o in self.required} - missing

    def counts(self, *, kind: Kind, available: bool, measured: bool) -> Counts:
        """Keep emission denominators independent from required structural units."""
        slots = (
            [s.id.value for s in self.alternative.slots if self._kind(s) == kind]
            if self.alternative
            else []
        )
        precision = (
            Ratio(numerator=self.correct[kind], denominator=self.emitted[kind])
            if available
            else unknown(reason="unobserved output")
        )
        recall = (
            Ratio(numerator=len(self.good.intersection(slots)), denominator=len(slots))
            if measured and (self.alternative or not self.required)
            else unknown(reason="unavailable mapping or stage")
        )
        return Counts(kind=kind, precision=precision, recall=recall)


@dataclass(frozen=True, slots=True, kw_only=True)
class _Identity:
    name: str
    kind: str
    endpoints: tuple[str | None, ...]
    bounds: tuple[int | None, int | None]
    shape: bytes | None
    parts: tuple[tuple[str, bytes], ...]
