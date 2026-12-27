"""Private semantic obligations, sufficient evidence and declarative consumer probes."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

from domain_kernel._evaluation.domain.codec import canonical, check, texts, unique
from domain_kernel._evaluation.domain.identifiers import (
    ObservableId,
    ProbeId,
    RubricId,
    WitnessGroupId,
)
from domain_kernel._evaluation.domain.sources import Locator
from domain_kernel.discovery.domain.identifiers.question_id import QuestionId
from domain_kernel.shared.validators.text_validation import TextValidation


class Severity(StrEnum):
    """Importance of an unmet obligation."""

    ERROR = "error"
    WARNING = "warning"


@dataclass(frozen=True, slots=True, kw_only=True)
class WitnessGroup:
    """All passages in one group are necessary. Any one complete group suffices."""

    id: WitnessGroupId
    members: Sequence[Locator]

    def __post_init__(self) -> None:
        members = unique(
            items=self.members, kind=Locator, key=lambda item: canonical(record=item).decode()
        )
        if not members:
            raise ValueError("Supply the required evidence")
        object.__setattr__(self, "members", members)
        _ = check(record=self)


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class Observable:
    """One shared semantic fact regardless of the number of supporting slots."""

    id: ObservableId
    question: QuestionId
    meaning: str
    source_role: str
    model_role: str
    witnesses: Sequence[WitnessGroup]
    qualifications: Sequence[str] = ()
    exclusions: Sequence[str] = ()
    conflicts: Sequence[str] = ()
    ambiguities: Sequence[str] = ()
    severity: Severity = Severity.ERROR

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "witnesses",
            unique(items=self.witnesses, kind=WitnessGroup, key=lambda item: item.id.value),
        )
        if not self.witnesses:
            raise ValueError("Required facts need sufficient evidence")
        object.__setattr__(self, "qualifications", texts(items=self.qualifications))
        object.__setattr__(self, "exclusions", texts(items=self.exclusions))
        object.__setattr__(self, "conflicts", texts(items=self.conflicts))
        object.__setattr__(self, "ambiguities", texts(items=self.ambiguities))
        _ = check(record=self)
        for value in (self.meaning, self.source_role, self.model_role):
            TextValidation.require_text(value=value, field="Observable meaning and roles")


_PAIR_SIZE = 2


class ProbeKind(StrEnum):
    """Closed checks for later adjudication across one complete mapping."""

    MUST_DIFFER = "must_differ"
    MUST_CO_REFER = "must_co_refer"
    FORBID_JOIN = "forbid_join"
    FORBID_EQUALITY = "forbid_equality"
    FORBID_CARDINALITY = "forbid_cardinality"
    FORBID_ASSERTION = "forbid_assertion"
    REQUIRE_UNCERTAINTY = "require_uncertainty"


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class Probe:
    """A typed consumer observation, never executable code."""

    id: ProbeId
    kind: ProbeKind
    question: QuestionId
    detail: str
    roles: Sequence[ObservableId] = ()
    severity: Severity = Severity.ERROR

    def __post_init__(self) -> None:
        roles = unique(
            items=self.roles,
            kind=ObservableId,
            key=lambda role: role.value,
            ordered=self.kind
            not in (ProbeKind.MUST_DIFFER, ProbeKind.MUST_CO_REFER, ProbeKind.FORBID_EQUALITY),
        )
        object.__setattr__(self, "roles", roles)
        _ = check(record=self)
        TextValidation.require_text(value=self.detail, field="Probe")
        if (
            self.kind in (ProbeKind.MUST_DIFFER, ProbeKind.MUST_CO_REFER, ProbeKind.FORBID_EQUALITY)
            and len(roles) != _PAIR_SIZE
        ):
            raise ValueError("Supply two distinct role references")


class Selection(StrEnum):
    """Select one complete mapping throughout the case."""

    WHOLE_CASE = "whole_case"
    BLIND_ADJUDICATION = "blind_adjudication"


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class Rubric:
    """Exact private mapping policy with one unit per shared observable."""

    id: RubricId
    description: str
    selection: Selection = Selection.WHOLE_CASE
    recall: Literal["distinct_required_only"] = field(default="distinct_required_only", init=False)

    def __post_init__(self) -> None:
        _ = check(record=self)
        TextValidation.require_text(value=self.description, field="Rubric")
