"""Separate locator resolution, component entailment and sufficient witness groups."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from domain_kernel._evaluation.domain.codec import canonical
from domain_kernel._evaluation.domain.results import EvidenceCounts, Ratio, unknown
from domain_kernel._evaluation.domain.sources import locate_lines

if TYPE_CHECKING:
    from collections.abc import Sequence

    from domain_kernel._evaluation.domain.identifiers import WitnessGroupId
    from domain_kernel._evaluation.domain.observables import Observable
    from domain_kernel._evaluation.domain.observations import Claim, Observation
    from domain_kernel._evaluation.domain.sources import ExecutionInput, Locator, SourcePin


def resolve(
    *, observation: Observation, inputs: ExecutionInput, pins: Sequence[SourcePin]
) -> dict[str, Locator]:
    """Resolve submitted occurrences in one pass per source, ignoring bad coordinates."""
    requested: dict[SourcePin, set[int]] = {}
    for c in observation.citations:
        requested.setdefault(c.location.pin, set()).add(c.location.line)
    valid: set[Locator] = set()
    for pin, text in zip(pins, inputs.sources, strict=True):
        if lines := requested.get(pin):
            count = text.count(inputs.parser.separator) + 1
            if present := {line for line in lines if line <= count}:
                valid.update(locate_lines(pin=pin, parser=inputs.parser, text=text, lines=present))
    return {c.id: c.location for c in observation.citations if c.location in valid}


@dataclass(slots=True, kw_only=True)
class Proof:
    """Accumulate member-level evidence, never sharing fragments across claims."""

    resolved: dict[str, Locator]
    links: int = 0
    supported: int = 0
    claims: int = 0
    complete: int = 0

    def assess(
        self, *, claim: Claim, expected: Observable | None, group: WitnessGroupId | None = None
    ) -> bool:
        """A usable association may still leave the whole assertion unproved."""
        self.links += len(claim.citations)
        self.claims += 1
        if expected is None:
            return False
        groups = [g for g in expected.witnesses if group is None or g.id == group]
        allowed = {m for g in groups for m in g.members}
        found: set[Locator] = set()
        for ref in claim.citations:
            location = self.resolved.get(ref.citation)
            if ref.role == expected.source_role and location is not None and location in allowed:
                self.supported += 1
                found.add(location)
        if any(found.issuperset(g.members) for g in groups):
            self.complete += 1
            return True
        return False

    def _in_scope(self, *, observation: Observation, excluded: Sequence[str]) -> set[str]:
        outside: set[str] = set()
        inside = {
            c for answer in observation.answers for alert in answer.alerts for c in alert.citations
        }
        for item in observation.emissions:
            refs = outside if item.id in excluded else inside
            refs.update(ref.citation for claim in item.claims for ref in claim.citations)
        return {c.id for c in observation.citations} - (outside - inside)

    def report(
        self,
        *,
        required: Sequence[Observable],
        observation: Observation,
        available: bool,
        excluded: Sequence[str],
    ) -> EvidenceCounts:
        """Compare every independently observed inventory directly to original locations."""
        original = {m for o in required for g in o.witnesses for m in g.members}

        def coverage(items: Sequence[Locator] | None) -> Ratio:
            if items is None:
                return unknown(reason="unobserved inventory")
            return Ratio(numerator=len(original.intersection(items)), denominator=len(original))

        def count(n: int, d: int) -> Ratio:
            if not available:
                return unknown(reason="unobserved output")
            return Ratio(numerator=n, denominator=d)

        scoped = self._in_scope(observation=observation, excluded=excluded)
        return EvidenceCounts(
            original=tuple(sorted(original, key=lambda m: canonical(record=m))),
            parsed=coverage(observation.parsed),
            issued=coverage(observation.issued),
            selected=coverage(observation.selected),
            resolution=count(len(self.resolved), len(observation.citations)),
            in_scope_resolution=count(len(scoped.intersection(self.resolved)), len(scoped)),
            support=count(self.supported, self.links),
            complete=count(self.complete, self.claims),
        )
