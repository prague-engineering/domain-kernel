"""Own the snapshot helper until its exclusions and file handles are released."""

from __future__ import annotations

import asyncio
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, final

from domain_kernel.maintenance.contracts import MaintenanceError
from domain_kernel.shared.infrastructure.persistence.database_completion import DatabaseCompletion

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable


async def run_io[T](operation: Callable[[], T]) -> T:
    """Join owned blocking work even if its caller is cancelled."""
    return await DatabaseCompletion.finish(asyncio.to_thread(operation))


@final
class Snapshot:
    """Read the selected SQLite image under local exclusion until publication."""

    def __init__(self) -> None:
        """Retain ownership even if cancellation arrives while a child starts."""
        self._child: asyncio.subprocess.Process | None = None

    async def _start(self) -> None:
        script = Path(__file__).with_name("snapshot_reader.py")
        self._child = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            str(script),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )

    async def _ask(self, *, message: str) -> bytes:
        child = self._child
        if child is None or child.stdin is None or child.stdout is None:
            raise MaintenanceError(reason="storage")
        child.stdin.write((message + "\n").encode())
        await child.stdin.drain()
        reply = await child.stdout.readline()
        if not reply:
            code = await child.wait()
            raise MaintenanceError(
                reason={2: "busy", 3: "integrity", 5: "source_changed"}.get(code, "storage")
            )
        return reply.strip()

    async def _close(self) -> None:
        if self._child is not None:
            if self._child.stdin:
                self._child.stdin.close()
            _ = await self._child.wait()

    async def seal(self) -> None:
        """Revalidate the selected file set without releasing the writer fence."""
        if await self._ask(message="seal") != b"sealed":
            raise MaintenanceError(reason="source_changed")

    @staticmethod
    @asynccontextmanager
    async def open(*, source: Path, image: Path) -> AsyncGenerator[Snapshot]:
        """Keep all child resources in scope until the last verification."""
        snapshot = Snapshot()
        try:
            await DatabaseCompletion.finish(snapshot._start())
            request = os.fsencode(source).hex() + "\n" + os.fsencode(image).hex()
            if await snapshot._ask(message=request) != b"ready":
                raise MaintenanceError(reason="storage")
            yield snapshot
        finally:
            await DatabaseCompletion.finish(snapshot._close())
