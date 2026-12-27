"""Trace real staged invocations independently from provider calls."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Generator
from contextlib import contextmanager
from typing import TYPE_CHECKING
from unittest.mock import patch

from domain_kernel.discovery.infrastructure.langgraph.stage_checkpoint import StageCheckpoint

if TYPE_CHECKING:
    from domain_kernel.discovery.infrastructure.langgraph.state import _State

type _Node = Callable[[_State], Awaitable[_State]]


@contextmanager
def traced_handlers() -> Generator[list[str]]:
    """Record entry to each selected callable, including handlers without calls."""
    trace: list[str] = []
    original = StageCheckpoint.checkpointed

    def instrument(self: StageCheckpoint, name: str, node: _Node) -> _Node:
        async def traced(state: _State) -> _State:
            trace.append(name)
            return await node(state)

        return original(self, name, traced)

    with patch.object(StageCheckpoint, "checkpointed", instrument):
        yield trace
