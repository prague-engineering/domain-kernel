"""Validate family boundaries and referential integrity across prepared revisions."""

from __future__ import annotations

from dataclasses import dataclass
from graphlib import TopologicalSorter
from typing import TYPE_CHECKING

from domain_kernel._evaluation.application.cases import PreparedCase
from domain_kernel._evaluation.application.expectations import BoundExpectations, ScoringManifest
from domain_kernel._evaluation.domain.codec import unique

if TYPE_CHECKING:
    from collections.abc import Sequence

    from domain_kernel._evaluation.application.cases import EvaluationCase, Split
    from domain_kernel._evaluation.domain.identifiers import CaseId, FamilyId
    from domain_kernel.shared.identifiers.opaque_identifier import OpaqueIdentifier


def _check_lineage(*, cases: Sequence[PreparedCase]) -> None:
    families: dict[FamilyId, Split] = {}
    owners: dict[OpaqueIdentifier, FamilyId] = {}
    declarations: dict[CaseId, EvaluationCase] = {}
    ancestry: TopologicalSorter[CaseId] = TopologicalSorter()
    for prepared in cases:
        case = prepared.case
        if families.setdefault(case.family, case.split) != case.split:
            raise ValueError("Contradictory family allocation")
        previous = declarations.setdefault(case.id, case)
        if previous.ancestry != case.ancestry or previous.family != case.family:
            raise ValueError("Inconsistent case ancestry")
        for source in case.sources:
            for identity in (source.pin.source, source.pin.revision):
                if owners.setdefault(identity, case.family) != case.family:
                    raise ValueError("Shared source lineage crosses families")
        ancestry.add(case.id, *case.ancestry)
    for case in declarations.values():
        for parent in case.ancestry:
            if parent not in declarations or declarations[parent].family != case.family:
                raise ValueError("Unknown or unrelated parent case")
    ancestry.prepare()


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class EvaluationInventory:
    """Check all supplied revisions and private associations before admitting a dataset."""

    cases: Sequence[PreparedCase]
    keys: Sequence[BoundExpectations]
    manifests: Sequence[ScoringManifest]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "cases",
            unique(items=self.cases, kind=PreparedCase, key=lambda item: item.case.digest.value),
        )
        object.__setattr__(
            self,
            "keys",
            unique(items=self.keys, kind=BoundExpectations, key=lambda item: item.digest.value),
        )
        object.__setattr__(
            self,
            "manifests",
            unique(items=self.manifests, kind=ScoringManifest, key=lambda item: item.digest.value),
        )

    def validate(self) -> None:
        """Reject contradictory partitions, dangling references and unverified coordinates."""
        _check_lineage(cases=self.cases)
        cases = {item.case.digest: item for item in self.cases}
        keys = {item.digest: item for item in self.keys}
        if set(cases) != {item.case_revision for item in self.manifests}:
            raise ValueError("Unresolved case revision")
        if set(keys) != {item.expectation_digest for item in self.manifests}:
            raise ValueError("Unresolved expectation revision")
        for manifest in self.manifests:
            case = cases[manifest.case_revision]
            if keys[manifest.expectation_digest].manifest(case=case) != manifest:
                raise ValueError("Inconsistent scoring manifest")
