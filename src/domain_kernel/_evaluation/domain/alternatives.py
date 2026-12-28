"""Separate coherent expected representations from observed emission inventories."""

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import TYPE_CHECKING, Literal

from domain_kernel._evaluation.domain.codec import Artifact, check, unique
from domain_kernel._evaluation.domain.identifiers import AlternativeId, ObservableId, SlotId
from domain_kernel._evaluation.domain.shapes import normalize_bodies
from domain_kernel.modeling.domain.bundle_shapes import parse_wire_record
from domain_kernel.modeling.domain.enums.definition_kind import DefinitionKind
from domain_kernel.modeling.domain.identifiers.definition_id import DefinitionId
from domain_kernel.shared.domain.types.definition_body import DefinitionBody
from domain_kernel.shared.validators.runtime_type_validation import RuntimeTypeValidation
from domain_kernel.shared.validators.sequence_validation import SequenceValidation
from domain_kernel.shared.validators.text_validation import TextValidation

if TYPE_CHECKING:
    from domain_kernel.shared.domain.types.definition_reference import DefinitionReference


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class EmissionSlot:
    """One required element, optionally qualified by an authoritative modeling body."""

    id: SlotId
    kind: DefinitionKind
    body: DefinitionBody | None = None

    def __post_init__(self) -> None:
        record = check(record=self)
        if self.body is None:
            return
        if self.body.kind is not self.kind:
            raise ValueError("Expected body and slot kind disagree")
        # A model part restored by a host can still retain caller-owned sequences.
        # Reconstruct the validated portable value, including all owner-relative IDs.
        if not isinstance(record, dict) or not isinstance(document := record["body"], dict):
            raise TypeError("Expected a portable definition body")
        detached = parse_wire_record(document=document, record=type(self.body))
        object.__setattr__(self, "body", detached)


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class Assignment:
    """A representation-specific part playing a shared observable role."""

    observable: ObservableId
    slot: SlotId
    role: str

    def __post_init__(self) -> None:
        _ = check(record=self)
        TextValidation.require_text(value=self.role, field="Model part")


def _normalize(*, slots: Sequence[EmissionSlot]) -> tuple[EmissionSlot, ...]:
    """Resolve typed graphs by author slot, then normalize local identities together."""
    bodies: dict[DefinitionReference, DefinitionBody] = {
        DefinitionId(value=slot.id.value): slot.body for slot in slots if slot.body is not None
    }
    normalized = normalize_bodies(supplied=bodies)
    return tuple(
        slot
        if slot.body is None
        else replace(slot, body=normalized[DefinitionId(value=slot.id.value)])
        for slot in slots
    )


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class Alternative:
    """One complete mapping, including every required structural element."""

    id: AlternativeId
    slots: Sequence[EmissionSlot]
    assignments: Sequence[Assignment]

    def __post_init__(self) -> None:
        slots = unique(items=self.slots, kind=EmissionSlot, key=lambda slot: slot.id.value)
        assignments = SequenceValidation.snapshot_sequence(
            items=self.assignments, item_type=Assignment, field="Assignments"
        )
        if not slots or {slot.id for slot in slots} != {item.slot for item in assignments}:
            raise ValueError("Assign every declared slot and only those slots")
        if len(set(assignments)) != len(assignments):
            raise ValueError("Duplicate observable assignment")
        object.__setattr__(self, "slots", _normalize(slots=slots))
        object.__setattr__(
            self,
            "assignments",
            tuple(
                sorted(
                    assignments,
                    key=lambda item: (item.observable.value, item.slot.value, item.role),
                )
            ),
        )
        _ = check(record=self)


class Delivery(StrEnum):
    """Distinguish a delivered inventory, explicit abstention and absent output."""

    DELIVERED = "delivered"
    ABSTAINED = "abstained"
    MISSING = "missing"


@dataclass(frozen=True, slots=True, kw_only=True)
class EmissionInventory(Artifact):
    """An observed multiset, preserving duplicates and extras outside the required inventory."""

    delivery: Delivery
    kinds: Sequence[DefinitionKind]
    format: Literal["evaluation.emissions.v1"] = field(
        default="evaluation.emissions.v1", init=False
    )

    def __post_init__(self) -> None:
        kinds = SequenceValidation.snapshot_sequence(
            items=self.kinds, item_type=DefinitionKind, field="Emissions"
        )
        object.__setattr__(self, "kinds", tuple(sorted(kinds)))
        _ = check(record=self)
        if self.delivery != Delivery.DELIVERED and kinds:
            raise ValueError("Only delivered output can contain emissions")

    def count(self, *, kind: DefinitionKind) -> int | None:
        """Return an observed count, leaving missing delivery undefined."""
        RuntimeTypeValidation.require_exact(
            value=kind, expected=DefinitionKind, field="Emission kind"
        )
        return None if self.delivery is Delivery.MISSING else self.kinds.count(kind)
