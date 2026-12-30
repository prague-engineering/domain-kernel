"""Persist dispatch ownership in the database shared by all clients of a workspace."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from uuid import uuid4

from domain_kernel.data_handling import DataAction, DataCategory
from domain_kernel.discovery.application.errors.dispatch_denied_error import DispatchDeniedError
from domain_kernel.discovery.application.errors.dispatch_uncertain_error import (
    DispatchUncertainError,
)
from domain_kernel.discovery.infrastructure.inference_access import InferenceAccess
from domain_kernel.shared.application.idempotency.invocation import Invocation
from domain_kernel.shared.application.protocols.pending_dispatches import PendingDispatches
from domain_kernel.shared.errors.database_schema_error import DatabaseSchemaError
from domain_kernel.shared.infrastructure.database_operation_error import DatabaseOperationError

if TYPE_CHECKING:
    from domain_kernel.discovery.application.requests.model_request import ModelRequest
    from domain_kernel.discovery.application.services.request_recorder import RequestRecorder
    from domain_kernel.shared.application.protocols.transaction import Transaction
    from domain_kernel.shared.application.protocols.unit_of_work_factory import UnitOfWorkFactory


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkspaceInferenceAccess(InferenceAccess):
    """Client-owned access shares the workspace's durable operation namespace."""

    resources: UnitOfWorkFactory[Transaction] = field(repr=False)

    recorder: RequestRecorder | None = field(default=None, repr=False, compare=False)

    async def reserve(
        self,
        *,
        request: ModelRequest,
        key: str,
        content: bytes | None = None,
        client_request_id: str | None = None,
    ) -> Invocation:
        """Commit a non-expiring marker before allowing any provider handoff."""
        if request.scope is None:
            raise DispatchDeniedError(message="Supply a scoped workspace request.")
        # The stable key excludes other workers. The unique hash fences this owner's cleanup.
        attempt = Invocation.resolve(
            project_id=request.scope.project_id,
            model_id=request.scope.model_id,
            actor=self.actor,
            operation="pending_model_dispatch",
            key=key,
            intent=uuid4().hex,
        )
        if self.recorder is not None:
            previous = self.recorder.logical.attempts
            if (
                previous
                and previous[-1].uncertain
                and not self.allows(
                    action=DataAction.PROCESS,
                    category=DataCategory.MODEL_REQUEST,
                    reference=previous[-1].id,
                )
            ):
                raise DispatchDeniedError(message="Reauthorize the exact uncertain attempt.")
            attempt = self.recorder.marker(default=attempt)
            await self.recorder.reserve(
                request=request,
                pending=attempt,
                content=content,
                client_request_id=client_request_id,
            )
            return attempt
        try:
            async with self.resources() as tx, tx.begin():
                if not isinstance(tx.operations, PendingDispatches):
                    raise DispatchDeniedError(
                        message="Use storage supporting durable dispatch claims."
                    )
                if not await tx.operations.reserve_dispatch(attempt=attempt):
                    raise DispatchUncertainError(
                        message="A provider attempt is unresolved. Reconcile it before retrying."
                    )
        except (DatabaseOperationError, DatabaseSchemaError, OSError):
            raise DispatchDeniedError(
                message="Restore the workspace dispatch store before retrying."
            ) from None
        return attempt

    async def resolve(self, *, attempt: Invocation) -> None:
        """Release the worker's marker with its discovery checkpoint when present."""
        if self.recorder is not None:
            await self.recorder.resolve(pending=attempt)
            return
        async with self.resources() as tx, tx.begin():
            if not isinstance(tx.operations, PendingDispatches):
                raise DispatchUncertainError(message="Restore the workspace dispatch store.")
            await tx.operations.resolve_dispatch(attempt=attempt)
