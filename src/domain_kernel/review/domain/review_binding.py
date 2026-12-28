"""Follow explicit, inspected source mappings within one coordinated decision."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from domain_kernel.shared.domain.policies.shape_traversal_policy import ShapeTraversalPolicy
from domain_kernel.shared.domain.value_objects.attribution_selector import AttributionSelector
from domain_kernel.shared.domain.value_objects.definition_support import EvidenceWitness

if TYPE_CHECKING:
    from collections.abc import Mapping

    from domain_kernel.shared.domain.entities.definition import Definition
    from domain_kernel.shared.domain.types.definition_reference import DefinitionReference
    from domain_kernel.shared.domain.value_objects.definition_support import (
        AttributionException,
        ProposedSupport,
        Qualification,
    )


def rebind(
    *, original: Definition, selected: Mapping[DefinitionReference, DefinitionReference]
) -> Definition:
    """Change only explicitly mapped definition references and retain nominal child IDs.

    Existing graph validation must establish that an inspected child still belongs to
    the selected target. A matching name is insufficient to identify a child.
    """
    body = ShapeTraversalPolicy.remap_shape(body=original.body, replacements=selected)
    return original if body == original.body else replace(original, body=body)


def reviewed_support(
    *, definition: Definition, support: ProposedSupport | None
) -> ProposedSupport | None:
    """Reselect affected assertions by exact member key and preserve every witness role."""
    if support is None:
        return None
    citations = {item.id: item for item in definition.evidence}

    def select(target: AttributionSelector) -> AttributionSelector:
        return AttributionSelector.select(
            body=definition.body, part=target.part, key=target.key, attribute_id=target.attribute_id
        )

    def qualify(limits: tuple[Qualification, ...]) -> tuple[Qualification, ...]:
        return tuple(replace(q, target=select(q.target)) if q.target else q for q in limits)

    def revise(item: AttributionException) -> AttributionException:
        selector = select(item.selector)
        return replace(
            item,
            selector=selector,
            qualifications=qualify(item.qualifications),
            evidence=tuple(
                replace(
                    group,
                    witnesses=tuple(
                        EvidenceWitness.cite(
                            evidence=citations[w.id],
                            meaning=definition.meaning,
                            selector=selector,
                            role=w.role,
                        )
                        for w in group.witnesses
                    ),
                )
                for group in item.evidence
            ),
        )

    return replace(
        support,
        qualifications=qualify(support.qualifications),
        exceptions=tuple(revise(item) for item in support.exceptions),
    )
