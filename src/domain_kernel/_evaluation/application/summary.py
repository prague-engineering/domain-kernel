"""Reduce an explicit assignment roster without dropping failures or pooling tracks."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from math import gcd
from typing import Literal

from domain_kernel._evaluation.application.cases import Split, Track
from domain_kernel._evaluation.application.scoring import Report
from domain_kernel._evaluation.application.tasks import Seal
from domain_kernel._evaluation.domain.alternatives import Delivery
from domain_kernel._evaluation.domain.codec import Artifact
from domain_kernel._evaluation.domain.identifiers import ObservableId
from domain_kernel._evaluation.domain.observations import Stage, Usage
from domain_kernel._evaluation.domain.results import Ratio, unknown
from domain_kernel.modeling.domain.enums.definition_kind import DefinitionKind
from domain_kernel.shared.identifiers.content_hash import ContentHash

_MINUTE = 60000


@dataclass(frozen=True, slots=True, kw_only=True)
class Total:
    """Partial totals explicitly name the rows without telemetry."""

    total: int | None
    missing: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class Cost:
    """Never add amounts in different currencies."""

    currency: str
    cost_micros: int
    failed_micros: int


@dataclass(frozen=True, slots=True, kw_only=True)
class Attempt:
    """Keep every observation including failures, replays and unsupported extraction."""

    seal: Seal
    report: ContentHash
    delivery: Delivery
    missed: tuple[ObservableId, ...]
    unsupported: tuple[DefinitionKind, ...]
    usage: Usage


@dataclass(frozen=True, slots=True, kw_only=True)
class TrackSummary:
    """Coverage and resource use for comparable assignments."""

    track: Track
    split: Split
    stage: Stage
    profile: str
    allowance: str
    trials: int
    coverage: Ratio
    usable: Ratio
    failed: tuple[str, ...]
    elapsed_ms: Total
    tokens: Total
    cached_tokens: Total
    active_ms: Total
    usable_cases: int
    reviewer_minutes: Ratio
    costs: tuple[Cost, ...]
    missing_cost: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class Summary(Artifact):
    """The full roster and separate aggregates for eligible assignments."""

    attempts: tuple[Attempt, ...]
    tracks: tuple[TrackSummary, ...]
    format: Literal["evaluation.summary.v1"] = field(default="evaluation.summary.v1", init=False)


def _failed(row: Attempt) -> bool:
    return row.usage.failure is not None or row.delivery == Delivery.MISSING


def _costs(*, rows: list[Attempt]) -> tuple[Cost, ...]:
    currencies = {r.usage.currency for r in rows if r.usage.currency is not None}

    def total(currency: str, *, failures: bool) -> int:
        return sum(
            r.usage.cost_micros
            for r in rows
            if r.usage.cost_micros is not None
            and r.usage.currency == currency
            and (not failures or _failed(r))
        )

    return tuple(
        Cost(
            currency=c, cost_micros=total(c, failures=False), failed_micros=total(c, failures=True)
        )
        for c in sorted(currencies)
    )


def _minutes(*, active: Total, usable: int) -> Ratio:
    if active.total is None or active.missing:
        return unknown(reason="incomplete active time")
    if active.total % _MINUTE:
        divisor = gcd(active.total, _MINUTE * usable)
        return Ratio(numerator=active.total // divisor, denominator=(_MINUTE * usable) // divisor)
    return Ratio(numerator=active.total // _MINUTE, denominator=usable)


def _track(*, rows: list[Attempt]) -> TrackSummary:
    def measure(read: Callable[[Usage], int | None]) -> Total:
        values = [v for r in rows if (v := read(r.usage)) is not None]
        return Total(
            total=sum(values) if values else None,
            missing=tuple(r.seal.blind_id for r in rows if read(r.usage) is None),
        )

    assigned = {r.seal.family for r in rows}
    usable = {r.seal.family for r in rows if not _failed(r)}
    usable_cases = {r.seal.manifest.case_id for r in rows if not _failed(r)}
    active = measure(lambda u: u.active_ms)
    seal = rows[0].seal
    return TrackSummary(
        track=seal.track,
        split=seal.split,
        stage=seal.stage,
        profile=seal.scope.profile,
        allowance=seal.scope.allowance,
        trials=len({r.seal.scope.trial for r in rows}),
        coverage=Ratio(
            numerator=sum(r.delivery != Delivery.MISSING for r in rows), denominator=len(rows)
        ),
        usable=Ratio(numerator=len(usable), denominator=len(assigned)),
        failed=tuple(r.seal.blind_id for r in rows if _failed(r)),
        elapsed_ms=measure(lambda u: u.elapsed_ms),
        tokens=measure(lambda u: u.tokens),
        cached_tokens=measure(lambda u: u.cached_tokens),
        active_ms=active,
        usable_cases=len(usable_cases),
        reviewer_minutes=_minutes(active=active, usable=len(usable_cases)),
        costs=_costs(rows=rows),
        missing_cost=tuple(r.seal.blind_id for r in rows if r.usage.cost_micros is None),
    )


def summarize(*, assigned: Sequence[Seal], reports: Sequence[Report]) -> Summary:
    """Require one row per assignment, including explicit missing outputs."""
    index = {r.seal: r for r in reports}
    if len(index) != len(reports) or len(index) != len(assigned) or index.keys() != set(assigned):
        raise ValueError("Supply each assignment exactly once")
    attempts: list[Attempt] = []
    groups: dict[tuple[Track, Split, Stage, str, str], list[Attempt]] = {}
    for seal in sorted(assigned, key=lambda s: s.digest.value):
        r = index[seal]
        out = r.observation
        row = Attempt(
            seal=seal,
            report=r.digest,
            delivery=out.delivery,
            missed=r.missed,
            unsupported=tuple(out.unsupported),
            usage=out.usage,
        )
        attempts.append(row)
        if seal.scope.replay_of is None:
            groups.setdefault(
                (seal.track, seal.split, seal.stage, seal.scope.profile, seal.scope.allowance), []
            ).append(row)
    return Summary(
        attempts=tuple(attempts), tracks=tuple(_track(rows=rows) for rows in groups.values())
    )
