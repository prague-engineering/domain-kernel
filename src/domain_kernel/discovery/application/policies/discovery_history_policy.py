"""Project the run's source, reader, request and admission checkpoints once."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Literal

from domain_kernel.discovery.domain.policies.schema_discovery_policy import SchemaDiscoveryPolicy
from domain_kernel.discovery.domain.value_objects.discovery_history import DiscoveryHistory
from domain_kernel.discovery.domain.value_objects.discovery_step import DiscoveryStep
from domain_kernel.discovery.domain.value_objects.replay_availability import ReplayAvailability

if TYPE_CHECKING:
    from domain_kernel.discovery.domain.identifiers.discovery_draft_id import DiscoveryDraftId
    from domain_kernel.discovery.domain.snapshots.discovery_draft import DiscoveryDraft
    from domain_kernel.discovery.domain.snapshots.discovery_run import DiscoveryRun
    from domain_kernel.discovery.domain.value_objects.invocation_index import InvocationIndex
    from domain_kernel.discovery.domain.value_objects.logical_request import LogicalRequest
    from domain_kernel.discovery.domain.value_objects.reader_invocation import ReaderInvocation


type _Checks = dict[Literal["questions", "mapping"], tuple[str, ...]]


class DiscoveryHistoryPolicy:
    """Expose durable order and observations without making a retry or billing decision."""

    @staticmethod
    def checks(draft: DiscoveryDraft) -> _Checks:
        """Read the same deferred checks that keep a partially admitted run unfinished."""
        from pydantic import TypeAdapter  # noqa: PLC0415 - Keep the public model import cold.

        receipt = TypeAdapter(dict[str, object]).validate_json(draft.schema_review_receipt or "{}")
        pending: _Checks = {}
        if passes := receipt.get("post_admission_pending"):
            pending["questions"] = TypeAdapter(
                tuple[Literal["whole-graph", "targeted"], ...]
            ).validate_python(passes)
        if receipt.get("mapping_pending"):
            pending["mapping"] = ("primary",)
        return pending

    @staticmethod
    def _request(*, request: LogicalRequest, order: int, superseded: bool) -> DiscoveryStep:
        """Show the last attributable outcome alongside the full chain of attempts."""
        if not request.complete_history:
            return DiscoveryStep(
                id=request.id,
                order=order,
                operation="request",
                dispatch="unknown",
                measurement_source="unknown",
                completed=False,
                invocation_id=request.invocation_id,
                request_id=request.id,
                attempt_ids=request.reservation_ids,
            )
        last = request.attempts[-1] if request.attempts else None
        replay = request.journal_reads[-1] if request.journal_reads else None
        validated = (
            replay is not None
            and last is not None
            and replay.attempt_id == last.id
            and replay.outcome == "success"
        )
        return DiscoveryStep(
            id=request.id,
            order=order,
            operation="request",
            dispatch="unreserved" if last is None else "possible" if last.uncertain else "observed",
            completed=validated
            or (
                last is not None
                and (last.outcome == "success" or (superseded and not last.uncertain))
            ),
            invocation_id=request.invocation_id,
            request_id=request.id,
            attempt_ids=request.reservation_ids,
            outcome="replayed" if validated else last.outcome if last else None,
            replay=last.replay if last else None,
        )

    @classmethod
    def _requests(
        cls,
        *,
        entry: InvocationIndex,
        reader: ReaderInvocation | None,
        steps: list[DiscoveryStep],
        admitted: DiscoveryDraftId | None,
        replaced: bool,
    ) -> None:
        """Keep resolved failures in the sequence after a replacement passes validation."""
        finished: set[tuple[str, str]] = set()
        observed: list[DiscoveryStep] = []
        requests = {req.id: req for req in reader.requests} if reader else {}
        for index in reversed(range(len(entry.requests))):
            slot = entry.requests[index]
            request = requests.get(slot.id)
            if request is None:
                observed.append(
                    DiscoveryStep(
                        id=slot.id,
                        order=len(steps) + index,
                        operation="request",
                        dispatch="unknown",
                        measurement_source="unknown",
                        completed=False,
                        invocation_id=entry.id,
                        request_id=slot.id,
                        attempt_ids=slot.reservation_ids,
                    )
                )
                continue
            stage = (request.stage, request.stage_pass)
            review = request.stage in (
                SchemaDiscoveryPolicy.COMPACT_REPAIR_STAGE,
                SchemaDiscoveryPolicy.MAPPING_STAGE,
            )
            item = cls._request(
                request=request,
                order=len(steps) + index,
                superseded=(replaced and review) or stage in finished,
            )
            if item.completed:
                finished.add(stage)
            # Admission has its own step. Keep previously completed requests stable.
            if review and item.outcome not in ("success", "replayed"):
                item = replace(item, draft_id=admitted)
            observed.append(item)
        steps.extend(reversed(observed))
        if (
            reader is not None
            and reader.boundary == "compact"
            and reader.outcome != "returned"
            and observed
            and all(step.completed for step in observed)
        ):
            steps.append(
                DiscoveryStep(
                    id=reader.id.value,
                    order=len(steps),
                    operation="reader",
                    dispatch="local",
                    completed=False,
                    invocation_id=reader.id,
                    outcome=reader.outcome,
                )
            )

    @staticmethod
    def _readers(
        *, run: DiscoveryRun, invocations: tuple[ReaderInvocation, ...], steps: list[DiscoveryStep]
    ) -> None:
        """Avoid representing a stage both as a pending reader and a pending request."""
        state = run.snapshot
        index = run.ledger.index if run.ledger else ()
        if not index and (run.admissions or run.sealed):
            DiscoveryHistoryPolicy._historical(run=run, steps=steps)
            return
        if not index:
            historical = run.ledger is None
            steps.append(
                DiscoveryStep(
                    id=f"{state.id.value}/reader",
                    order=len(steps),
                    operation="reader",
                    dispatch="unknown" if historical else "unreserved",
                    measurement_source="unknown" if historical else "sdk",
                    completed=state.discovery_id is not None,
                    draft_id=state.discovery_id,
                )
            )
        owners = {item.frame.invocation_id: item.frame for item in run.admissions}
        predecessors = {item.frame.prior for item in run.admissions if item.frame.prior}
        readers = {reader.id: reader for reader in invocations}
        for entry in index:
            reader = readers.get(entry.id)
            if not entry.requests and reader is None:
                steps.append(
                    DiscoveryStep(
                        id=entry.id.value,
                        order=len(steps),
                        operation="reader",
                        dispatch="unknown",
                        measurement_source="unknown",
                        completed=False,
                        invocation_id=entry.id,
                    )
                )
            elif reader and (not entry.requests or reader.boundary == "custom"):
                steps.append(
                    DiscoveryStep(
                        id=reader.id.value,
                        order=len(steps),
                        operation="reader",
                        dispatch="opaque" if reader.boundary == "custom" else "unreserved",
                        completed=reader.outcome == "returned",
                        invocation_id=reader.id,
                        outcome=reader.outcome,
                    )
                )
            admitted = owners.get(entry.id)
            DiscoveryHistoryPolicy._requests(
                entry=entry,
                reader=reader,
                steps=steps,
                admitted=admitted.draft_id if admitted else None,
                replaced=admitted is not None and admitted.draft_id in predecessors,
            )
            sealed = (
                run.sealed if run.sealed and run.sealed.frame.invocation_id == entry.id else None
            )
            if not (admitted or sealed or (reader and reader.outcome == "returned")):
                continue
            steps.append(
                DiscoveryStep(
                    id=f"{entry.id.value}/admission",
                    order=len(steps),
                    operation="admission",
                    dispatch="local",
                    completed=admitted is not None,
                    invocation_id=entry.id,
                    outcome="admitted" if admitted else "sealed" if sealed else None,
                    draft_id=admitted.draft_id if admitted else sealed.draft.id if sealed else None,
                )
            )

    @staticmethod
    def _deferred_checks(
        *,
        run: DiscoveryRun,
        invocations: tuple[ReaderInvocation, ...],
        steps: list[DiscoveryStep],
        checks: _Checks,
    ) -> None:
        """Attach each pending pass to its exact admitted reader, even after a valid reply."""
        owner = run.admissions[-1].frame if run.admissions else None
        invocation_id = owner.invocation_id if owner else None
        reader = next((item for item in invocations if item.id == invocation_id), None)
        # A question pass can leave checks unfinished despite a valid reply.
        # Mapping validates each batch before starting another. A pending mapping
        # after a successful batch belongs to work that never reached reservation.
        entry = (
            next((item for item in run.ledger.index if item.id == invocation_id), None)
            if run.ledger
            else None
        )
        requests = (
            {(slot.stage, slot.stage_pass): slot.id for slot in entry.requests} if entry else {}
        )
        positions = {step.request_id: i for i, step in enumerate(steps) if step.request_id}
        for check, passes in checks.items():
            stage = (
                SchemaDiscoveryPolicy.MAPPING_STAGE
                if check == "mapping"
                else SchemaDiscoveryPolicy.COMPACT_REPAIR_STAGE
            )
            for name in passes:
                request = requests.get((stage, name))
                index = positions[request] if request else None
                if index is not None and (check == "questions" or not steps[index].completed):
                    steps[index] = replace(
                        steps[index],
                        completed=False,
                        draft_id=owner.draft_id if owner else run.snapshot.discovery_id,
                    )
                    continue
                steps.append(
                    DiscoveryStep(
                        id=f"{run.snapshot.id.value}/{check}/{name}",
                        order=len(steps),
                        operation=check,
                        dispatch="unreserved" if reader else "unknown",
                        measurement_source="sdk" if reader else "unknown",
                        completed=False,
                        invocation_id=invocation_id,
                        draft_id=owner.draft_id if owner else run.snapshot.discovery_id,
                    )
                )

    @staticmethod
    def _historical(*, run: DiscoveryRun, steps: list[DiscoveryStep]) -> None:
        """A pre-ledger admission identifies an owner without proving any dispatch history."""
        frames = tuple(item.frame for item in run.admissions)
        for frame in frames + ((run.sealed.frame,) if run.sealed else ()):
            steps.append(
                DiscoveryStep(
                    id=frame.invocation_id.value,
                    order=len(steps),
                    operation="reader",
                    dispatch="unknown",
                    measurement_source="unknown",
                    completed=True,
                    invocation_id=frame.invocation_id,
                    draft_id=frame.draft_id,
                )
            )
            steps.append(
                DiscoveryStep(
                    id=f"{frame.invocation_id.value}/admission",
                    order=len(steps),
                    operation="admission",
                    dispatch="local",
                    completed=frame in frames,
                    invocation_id=frame.invocation_id,
                    draft_id=frame.draft_id,
                )
            )

    @staticmethod
    def _alignments(*, run: DiscoveryRun, steps: list[DiscoveryStep]) -> None:
        """Preserve completed draft/alignment pairs when later work admits another draft."""
        pairs = {
            item.discovery_id: item.reconciliation_id
            for item in (*run.previous_outcomes, run.snapshot)
            if item.discovery_id and item.reconciliation_id
        }
        owners = {item.frame.draft_id: item.frame.invocation_id for item in run.admissions}
        current = run.admissions[-1].frame.draft_id if run.admissions else run.snapshot.discovery_id
        drafts = list(pairs)
        if current is not None and current not in pairs:
            drafts.append(current)
        alignments = {
            draft: DiscoveryStep(
                id=f"{run.snapshot.id.value}/alignment/{draft.value}",
                order=0,
                operation="alignment",
                dispatch="local",
                completed=draft in pairs,
                invocation_id=owners.get(draft),
                draft_id=draft,
                alignment_id=pairs.get(draft),
            )
            for draft in drafts
        }
        prior = tuple(steps)
        steps.clear()
        for step in prior:
            steps.append(replace(step, order=len(steps)))
            if step.operation == "admission" and step.draft_id in alignments:
                steps.append(replace(alignments.pop(step.draft_id), order=len(steps)))
        for historical in alignments.values():
            steps.append(replace(historical, order=len(steps)))

    @classmethod
    def _project_invocations(
        cls,
        *,
        run: DiscoveryRun,
        availability: dict[str, ReplayAvailability],
        unmatched: frozenset[str],
    ) -> tuple[ReaderInvocation, ...]:
        """Never trust a historical retention setting as evidence of present readability."""
        if run.ledger is None:
            return ()
        result: list[ReaderInvocation] = []
        for record in run.ledger.invocations:
            fallback: dict[str, ReplayAvailability] = {}
            for capture in record.captures:
                if capture.attempt_id in availability:
                    continue
                prior = fallback.get(capture.attempt_id)
                fallback[capture.attempt_id] = ReplayAvailability(
                    request="restricted"
                    if capture.request or (prior and prior.request == "restricted")
                    else "omitted",
                    response="restricted"
                    if capture.response or (prior and prior.response == "restricted")
                    else "omitted",
                )
            availability.update(fallback)
            requests = tuple(
                replace(
                    req,
                    unmatched_dispatch=req.unmatched_dispatch or req.id in unmatched,
                    attempts=tuple(
                        replace(item, replay=availability.get(item.id, item.replay))
                        for item in req.attempts
                    ),
                )
                for req in record.header.requests
            )
            result.append(replace(record.header, requests=requests))
        return tuple(result)

    @classmethod
    def project(
        cls,
        *,
        run: DiscoveryRun,
        availability: dict[str, ReplayAvailability],
        deferred: frozenset[DiscoveryDraftId],
        unmatched: frozenset[str],
        checks: _Checks,
    ) -> DiscoveryHistory:
        """Use a single detached version, including historical gaps and unfinished sources."""
        state, ledger = run.snapshot, run.ledger
        invocations = cls._project_invocations(
            run=run, availability=availability, unmatched=unmatched
        )
        steps = [
            DiscoveryStep(
                id=f"{state.id.value}/source/{index}",
                order=index,
                operation="source",
                dispatch="local" if ledger else "unknown",
                completed=task.draft_id is not None,
                draft_id=task.draft_id,
                source_id=task.source.source_id,
                revision_id=task.source.revision_id,
                alignment_id=task.alignment_id,
                outcome="failed" if task.failure else None,
                measurement_source="sdk" if ledger else "unknown",
            )
            for index, task in enumerate(run.tasks)
        ]
        cls._readers(run=run, invocations=invocations, steps=steps)
        cls._alignments(run=run, steps=steps)
        for index, task in enumerate(run.tasks):
            if task.draft_id in deferred:
                steps.append(
                    DiscoveryStep(
                        id=f"{state.id.value}/source/{index}/coverage",
                        order=len(steps),
                        operation="coverage",
                        dispatch="local",
                        completed=False,
                        draft_id=task.draft_id,
                        source_id=task.source.source_id,
                        revision_id=task.source.revision_id,
                    )
                )
        if checks:
            cls._deferred_checks(run=run, invocations=invocations, steps=steps, checks=checks)
        ordered = sorted(steps, key=lambda step: (step.order, step.id))
        return DiscoveryHistory(
            run_id=state.id,
            version=state.version,
            status=state.status,
            parent_run_id=state.parent_run_id,
            experiment_from_id=state.experiment_from_id,
            intent=ledger.intent if ledger else None,
            policy=ledger.profile.identity if ledger else None,
            key_version=ledger.key_version if ledger else None,
            mechanism="DKEX1/HMAC-SHA256" if ledger else None,
            invocations=invocations,
            completed_steps=tuple(step for step in ordered if step.completed),
            outstanding_steps=tuple(step for step in ordered if not step.completed),
        )
