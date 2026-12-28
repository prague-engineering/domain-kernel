"""Bind validated, detached #86 symbols to one durable identity inventory."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final

from domain_kernel.modeling.domain.identifiers.activity_id import ActivityId
from domain_kernel.modeling.domain.identifiers.attribute_id import AttributeId
from domain_kernel.modeling.domain.identifiers.condition_id import ConditionId
from domain_kernel.modeling.domain.identifiers.event_id import EventId
from domain_kernel.modeling.domain.identifiers.flow_id import FlowId
from domain_kernel.modeling.domain.identifiers.gateway_id import GatewayId
from domain_kernel.modeling.domain.identifiers.key_id import KeyId
from domain_kernel.modeling.domain.identifiers.role_id import RoleId
from domain_kernel.shared.domain.value_objects.attribution_selector import (
    AttributionPart,
    AttributionSelector,
)

if TYPE_CHECKING:
    from domain_kernel.discovery.domain.value_objects.proposal_assertion import ProposalAssertion
    from domain_kernel.shared.domain.types.definition_body import DefinitionBody
    from domain_kernel.shared.domain.value_objects.definition_support import (
        Qualification,
    )
    from domain_kernel.shared.identifiers.opaque_identifier import OpaqueIdentifier


GENERATED: Final[dict[AttributionPart, type[OpaqueIdentifier]]] = {
    AttributionPart.ACTIVITY: ActivityId,
    AttributionPart.ATTRIBUTE: AttributeId,
    AttributionPart.CONDITION: ConditionId,
    AttributionPart.EVENT: EventId,
    AttributionPart.FLOW: FlowId,
    AttributionPart.GATEWAY: GatewayId,
    AttributionPart.KEY: KeyId,
    AttributionPart.ROLE: RoleId,
}


@dataclass(frozen=True, slots=True, kw_only=True)
class ProposalSelectionPolicy:
    """Reselect the same nested claims on the rewritten content."""

    keys: dict[OpaqueIdentifier, str]
    body: DefinitionBody

    def select(self, original: AttributionSelector) -> AttributionSelector:
        """Recompute the digest of the rewritten child."""
        nominal = GENERATED.get(original.part)
        attribute = original.attribute_id
        return AttributionSelector.select(
            body=self.body,
            part=original.part,
            key=original.key if nominal is None else self.keys[nominal(value=original.key)],
            attribute_id=AttributeId(value=self.keys[attribute]) if attribute is not None else None,
        )

    def limits(self, items: tuple[Qualification, ...]) -> tuple[Qualification, ...]:
        """Rebind only qualifications targeting a specific member."""
        return tuple(
            replace(item, target=self.select(item.target)) if item.target is not None else item
            for item in items
        )

    def assertion(self, item: ProposalAssertion) -> ProposalAssertion:
        """Preserve witness ordering on the original assertion."""
        return replace(
            item,
            selector=self.select(item.selector) if item.selector else None,
            qualifications=self.limits(item.qualifications),
        )
