"""Separate exact counts, observations, and independent integrity outcomes."""

from dataclasses import dataclass
from enum import StrEnum

from domain_kernel._evaluation.domain.codec import check
from domain_kernel._evaluation.domain.identifiers import ProbeId
from domain_kernel._evaluation.domain.observations import DetailKind
from domain_kernel._evaluation.domain.sources import Locator
from domain_kernel.discovery.domain.identifiers.question_id import QuestionId
from domain_kernel.modeling.domain.enums.definition_kind import DefinitionKind


@dataclass(frozen=True, slots=True, kw_only=True)
class Ratio:
    """Observed counts. None means unavailable and a measured zero divisor is undefined."""

    numerator: int | None
    denominator: int | None
    reason: str | None = None

    def __post_init__(self) -> None:
        _ = check(record=self)
        if self.numerator is None or self.denominator is None:
            if self.numerator is not None or self.denominator is not None or not self.reason:
                raise ValueError("Supply both counts or explain their absence")
        elif min(self.numerator, self.denominator) < 0:
            raise ValueError("Negative count")
        elif not self.denominator:
            object.__setattr__(self, "reason", self.reason or "empty denominator")
        elif self.reason is not None:
            raise ValueError("Measured ratios do not need a reason")


def unknown(*, reason: str) -> Ratio:
    """Represent an unavailable measurement."""
    return Ratio(numerator=None, denominator=None, reason=reason)


@dataclass(frozen=True, slots=True, kw_only=True)
class Counts:
    """One unit kind's actual precision and slot recall."""

    kind: DefinitionKind | DetailKind
    precision: Ratio
    recall: Ratio


class Error(StrEnum):
    """Fixed diagnostic vocabulary."""

    UNSUPPORTED = "unsupported"
    CONTRADICTION = "contradiction"
    FABRICATION = "fabrication"
    DUPLICATE = "duplicate"
    FALSE_MERGE = "false_merge"
    FALSE_SPLIT = "false_split"
    WRONG_JOIN = "wrong_join"
    WRONG_ROLE = "wrong_role"
    WRONG_DATE = "wrong_date"
    WRONG_FORCE = "wrong_force"
    CHANGED_EXCEPTION = "changed_exception"
    COUNTEREXAMPLE = "counterexample"
    WRONG_SHAPE = "wrong_shape"
    REJECTED = "rejected"
    MISSING = "missing"


class IssueOrigin(StrEnum):
    """Distinguish IDs from independent inventories, even when their spelling coincides."""

    EMISSION = "emission"
    SLOT = "slot"
    PROBE = "probe"
    OBSERVABLE = "observable"
    REVIEW = "review"
    DELIVERY = "delivery"


@dataclass(frozen=True, slots=True, kw_only=True)
class ScoringIssue:
    """Identify the concrete item or probe behind a failure."""

    item: str
    error: Error
    critical: bool
    part: str | None = None
    origin: IssueOrigin = IssueOrigin.EMISSION
    question: QuestionId | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class ProbeResult:
    """A common consumer check and any observed boundary examples."""

    probe: ProbeId
    passed: bool | None
    conforming: bool | None = None
    near_miss_rejected: bool | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class EvidenceCounts:
    """Independent passage inventory and distinct proof questions."""

    original: tuple[Locator, ...]
    parsed: Ratio
    issued: Ratio
    selected: Ratio
    resolution: Ratio
    in_scope_resolution: Ratio
    support: Ratio
    complete: Ratio
