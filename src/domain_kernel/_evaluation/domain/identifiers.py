"""Author-assigned stable identities, independent of extracted model identifiers."""

from dataclasses import dataclass

from domain_kernel.shared.identifiers.opaque_identifier import OpaqueIdentifier


@dataclass(frozen=True, slots=True)
class CaseId(OpaqueIdentifier):
    """Identify one case across its revisions."""


@dataclass(frozen=True, slots=True)
class FamilyId(OpaqueIdentifier):
    """Identify the independent family of related cases."""


@dataclass(frozen=True, slots=True)
class ObservableId(OpaqueIdentifier):
    """Identify one semantic obligation."""


@dataclass(frozen=True, slots=True)
class AlternativeId(OpaqueIdentifier):
    """Identify one coherent representation."""


@dataclass(frozen=True, slots=True)
class SlotId(OpaqueIdentifier):
    """Identify a required structural element in a representation."""


@dataclass(frozen=True, slots=True)
class WitnessGroupId(OpaqueIdentifier):
    """Identify one independently sufficient set of passages."""


@dataclass(frozen=True, slots=True)
class RubricId(OpaqueIdentifier):
    """Identify the rubric across its revisions."""


@dataclass(frozen=True, slots=True)
class ProbeId(OpaqueIdentifier):
    """Identify a common consumer observation."""
