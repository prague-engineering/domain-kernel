"""Restore and publish complete graph progress at exact stage boundaries."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, final

from domain_kernel.data_handling import DataAction, DataCategory
from domain_kernel.discovery.infrastructure.checkpoint.checkpoint import Checkpoint

if TYPE_CHECKING:
    from collections.abc import (
        Awaitable,
        Callable,
    )

    from domain_kernel.discovery.infrastructure.langgraph.execution_state import ExecutionState
    from domain_kernel.discovery.infrastructure.langgraph.state import _State


@final
class StageCheckpoint:
    """Restore and publish complete graph progress at exact stage boundaries."""

    def __init__(self, *, state: ExecutionState) -> None:
        """Bind the request state and the stages needed for this responsibility."""
        self._state = state

    async def restore(self) -> Checkpoint | None:
        """Reopen the last verified checkpoint and restore its captured stage state."""
        if not self._state.config.retain_responses:
            return None

        allow_read = self._state.config.access.allows(
            action=DataAction.READ,
            category=DataCategory.MODEL_RESPONSE,
            reference=self._state.checkpoint_key,
        )
        saved, self._state.checkpoint_only = await asyncio.to_thread(
            self._load, allow_read=allow_read
        )
        if saved is not None:
            self._state.receipts = saved.receipts
            self._state.aliases = saved.aliases
            self._state.edge_findings = saved.edge_findings
            self._state.endpoint_evidence = saved.endpoint_evidence
            self._state.held_recovery = saved.held_recovery
            self._state.omission_windows = saved.omission_windows
            self._state.focused_omissions = saved.focused_omissions
            self._state.decisions_audit = saved.endpoint_decisions

        return saved

    def _load(self, *, allow_read: bool) -> tuple[Checkpoint | None, bool]:
        """Determine capabilities once, before a miss could create a new journal."""
        config = self._state.config
        disconnected = (
            config.gateway is None
            and all(route.gateway is None for route in config.stage_routes.values())
            and config.decision_provider() is None
        )
        journals = [self._state.recording, *self._state.stage_recordings.values()]
        if self._state.decisions_gate is not None:
            journals.append(self._state.decisions_gate.journal)
        return self._state.checkpoints.load(allow_read=allow_read), disconnected and not any(
            journal.path.exists() for journal in journals
        )

    def checkpointed(
        self, name: str, node: Callable[[_State], Awaitable[_State]]
    ) -> Callable[[_State], Awaitable[_State]]:
        """Wrap a stage so its completed state is published under the original stage name."""

        async def checkpoint(state: _State) -> _State:
            """Run the stage before advancing its private checkpoint."""
            result = await node(state)
            if (
                self._state.config.retain_responses
                and not self._state.checkpoint_only
                and self._state.config.access.may_capture(reference=self._state.checkpoint_key)
            ):
                snapshot = Checkpoint(
                    request_key=self._state.checkpoint_key,
                    stage=name,
                    batches=result["batches"],
                    receipts=self._state.receipts,
                    aliases=self._state.aliases,
                    edge_findings=self._state.edge_findings,
                    endpoint_evidence=self._state.endpoint_evidence,
                    held_recovery=self._state.held_recovery,
                    omission_windows=self._state.omission_windows,
                    focused_omissions=self._state.focused_omissions,
                    endpoint_decisions=self._state.decisions_audit,
                )
                await asyncio.to_thread(self._state.checkpoints.save, checkpoint=snapshot)

            return result

        return checkpoint
