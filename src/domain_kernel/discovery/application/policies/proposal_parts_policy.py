"""Bind validated, detached #86 symbols to one durable identity inventory."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from domain_kernel.modeling.domain.identifiers.attribute_id import AttributeId
from domain_kernel.modeling.domain.identifiers.definition_id import DefinitionId
from domain_kernel.shared.domain.policies.local_parts_policy import LocalPartsPolicy
from domain_kernel.shared.domain.policies.shape_traversal_policy import ShapeTraversalPolicy
from domain_kernel.shared.domain.validators.definition_body_validation import (
    DefinitionBodyValidation,
)
from domain_kernel.shared.domain.value_objects.model_term_reference import ModelTermReference
from domain_kernel.shared.domain.value_objects.rule_definition import RuleDefinition
from domain_kernel.shared.domain.value_objects.semantic_link_definition import (
    SemanticLinkDefinition,
)

if TYPE_CHECKING:
    from domain_kernel.shared.domain.types.definition_body import DefinitionBody
    from domain_kernel.shared.domain.types.definition_reference import DefinitionReference
    from domain_kernel.shared.domain.types.semantic_term import SemanticTerm
    from domain_kernel.shared.identifiers.opaque_identifier import OpaqueIdentifier


@dataclass(frozen=True, slots=True, kw_only=True)
class ProposalPartsPolicy:
    """Rebuild nominal children and owner-specific reference positions."""

    definitions: dict[DefinitionReference, DefinitionReference]
    children: dict[DefinitionId, dict[OpaqueIdentifier, str]]

    def attribute(self, *, owner: DefinitionReference, field: AttributeId) -> AttributeId:
        """Keep pre-existing field IDs intact. Only local owners receive new IDs."""
        if isinstance(owner, DefinitionId) and owner in self.children:
            return AttributeId(value=self.children[owner][field])
        return field

    def endpoint(self, term: SemanticTerm) -> SemanticTerm:
        """Resolve the owner before replacing the selected attribute."""
        if isinstance(term, ModelTermReference) and term.local_path:
            attribute = self.attribute(
                owner=term.definition, field=AttributeId(value=term.local_path[1])
            )
            return replace(term, local_path=("attributes", attribute.value))
        return term

    def body(self, *, local: DefinitionId, body: DefinitionBody) -> DefinitionBody:
        """Rebuild nominal parts first, then owner-relative paths and definition edges."""
        copy = LocalPartsPolicy.rebind_local_parts(body=body, identities=self.children[local])
        if isinstance(copy, SemanticLinkDefinition):
            copy = replace(
                copy, subject=self.endpoint(copy.subject), object=self.endpoint(copy.object)
            )
        elif isinstance(copy, RuleDefinition):
            rule = copy.cardinality
            if rule is not None and rule.when is not None:
                field = self.attribute(owner=rule.focus, field=rule.when.attribute)
                copy = replace(
                    copy, cardinality=replace(rule, when=replace(rule.when, attribute=field))
                )
        result = ShapeTraversalPolicy.remap_shape(body=copy, replacements=self.definitions)
        DefinitionBodyValidation.require_definition_body(body=result)
        return result
