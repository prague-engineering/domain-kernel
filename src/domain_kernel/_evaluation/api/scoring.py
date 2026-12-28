"""Compose verified file snapshots with the pure application service."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from domain_kernel._evaluation.application.scoring import measure
from domain_kernel._evaluation.domain.observables import Selection

if TYPE_CHECKING:
    from collections.abc import Sequence

    from domain_kernel._evaluation.application.scoring import Report
    from domain_kernel._evaluation.application.tasks import ScoringTask
    from domain_kernel._evaluation.domain.observations import Observation
    from domain_kernel._evaluation.domain.policy import Policy
    from domain_kernel._evaluation.infrastructure.judgments import Judgments


def score(
    *,
    task: ScoringTask,
    observation: Observation,
    judgments: Judgments | None = None,
    policy: Policy | None = None,
    previous: Report | None = None,
) -> Report:
    """Grade a sealed observation offline, retaining any authorized correction history."""
    seal = task.seal
    if (
        previous
        and seal
        and (
            previous.seal.manifest,
            previous.seal.guide_digest,
            previous.seal.alternative,
            previous.seal.scope,
            previous.seal.reviews,
        )
        != (seal.manifest, seal.guide_digest, seal.alternative, seal.scope, seal.reviews)
    ):
        raise ValueError(
            "Revised mapping requires blind adjudication and complete cohort rescoring"
        )
    record = judgments.verified() if judgments else None
    if (
        previous
        and previous.judgment_digest
        and previous.seal == seal
        and (
            record is None or previous.judgment_digest not in (record.digest, record.parent_digest)
        )
    ):
        raise ValueError("Link judgment corrections to the prior decision set")
    return measure(
        policy=policy,
        task=task,
        observation=observation,
        record=record,
        previous=previous,
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class Revision:
    """One authorized replacement assignment for a saved blind observation."""

    task: ScoringTask
    judgments: Judgments


def rescore(*, previous: Sequence[Report], revisions: Sequence[Revision]) -> tuple[Report, ...]:
    """Apply one blind-adjudicated rubric to the custodian's entire affected cohort."""
    by_id = {r.task.seal.blind_id: r for r in revisions if r.task.seal}
    roster = {r.seal.blind_id for r in previous}
    if (
        not roster
        or len(roster) != len(previous)
        or roster != by_id.keys()
        or len(revisions) != len(previous)
    ):
        raise ValueError("Supply the complete cohort once")
    manifests = {(r.seal.manifest, r.seal.guide_digest) for r in previous}
    revised = {(s.manifest, s.guide_digest) for r in revisions if (s := r.task.seal)}
    if len(manifests) != 1 or len(revised) != 1:
        raise ValueError("Use one shared rubric throughout the cohort")
    result: list[Report] = []
    for old in previous:
        new = by_id[old.seal.blind_id]
        seal = new.task.seal
        if (
            not seal
            or seal.manifest.rubric_digest == old.seal.manifest.rubric_digest
            or new.task.key.expectations.rubric.selection != Selection.BLIND_ADJUDICATION
            or (seal.scope, seal.manifest.case_revision)
            != (old.seal.scope, old.seal.manifest.case_revision)
        ):
            raise ValueError("Require a revised blind rubric on the same assignments")
        report = measure(
            task=new.task,
            observation=old.observation,
            record=new.judgments.verified(),
            previous=old,
            policy=old.policy,
        )
        if report.unresolved:
            raise ValueError("Unresolved cohort mapping")
        result.append(report)
    return tuple(result)
