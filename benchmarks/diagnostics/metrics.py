"""Descriptive technical counts for the existing paired reader benchmark."""

from typing import Self

from pydantic import NonNegativeInt, model_validator

from benchmarks.diagnostics.trace import Arm, Artifact, Text
from benchmarks.diagnostics.views import Link, View
from benchmarks.procurement_data import Target
from benchmarks.procurement_score import Grade, Review, tally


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


def score_view(
    view: View, *, reference: Reference, links: tuple[Link, ...], source: str
) -> Snapshot:
    """Match witnessed meanings and all required anchor locations, never proposal titles."""
    required = {t.id: t for t in reference.targets if t.disposition == "required"}
    abstain = {t.id: t for t in reference.targets if t.disposition == "clarification"}
    grades: list[Grade] = []
    recovered: set[str] = set()
    unknown: list[str] = []
    correct = issued = 0
    grounded = view.grounded_positions()
    for i, p in enumerate(view.proposals, 1):
        candidates = [m for m in links if m.position == i and m.kind == p.kind]
        matched = {
            target.id: target
            for target in required.values()
            if p.kind == target.kind
            and any(_meaning(target, link, p.meaning) for link in candidates)
        }
        if candidates and not matched:
            unknown.append(p.id)
        expected = {(e.source, e.locator, e.quote) for t in matched.values() for e in t.evidence}
        pairs = {
            (j, key)
            for j, a in enumerate(p.evidence)
            for key in expected
            if a.revision.removeprefix("sha256:") == source
            and a.source == key[0]
            and a.locator == key[1]
            and key[2] in a.quote
        }
        valid = len({j for j, _ in pairs})
        correct += valid
        issued += len(p.evidence)
        supported = (
            i in grounded
            and bool(matched)
            and {e for _, e in pairs} == expected
            and valid == len(p.evidence)
        )
        if supported:
            recovered.update(matched)
        # One emitted proposal can combine several independently keyed facts.
        grades.append(Grade(proposal=p.id, verdict="extension" if supported else "unsupported"))
    counts = tally(
        review=Review(reviewer="source checks", grades=tuple(grades)),
        proposals={p.id for p in view.proposals},
        required=set(required),
    )
    justified = {
        (t.id, i)
        for t in abstain.values()
        for i, q in enumerate(view.clarifications, 1)
        if any(m.kind == "clarification" and m.position == i and _meaning(t, m, q) for m in links)
    }
    return Snapshot(
        recall=Count(hits=len(recovered), total=len(required)),
        precision=Count(hits=counts["correct"], total=counts["proposals"]),
        evidence=Count(hits=correct, total=issued),
        abstention=Count(hits=len({name for name, _ in justified}), total=len(abstain)),
        unwarranted=len(view.clarifications) - len({i for _, i in justified}),
        unresolved=tuple(unknown),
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
