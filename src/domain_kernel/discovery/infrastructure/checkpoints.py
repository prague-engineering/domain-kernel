"""Private content-addressed state objects and atomic, run-scoped graph checkpoints."""

from __future__ import annotations

from pathlib import Path
from tempfile import NamedTemporaryFile

from domain_kernel.discovery.infrastructure.replay.private_database import PrivateDatabase


class Checkpoints:
    """Write private files through atomic replacement."""

    @staticmethod
    def write_private(*, path: Path, payload: bytes) -> None:
        """Publish complete owner-only bytes atomically."""
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)

        PrivateDatabase.require_private(path=path.parent, directory=True)
        temporary: Path | None = None
        try:
            with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
                temporary = Path(stream.name)
                PrivateDatabase.require_private(path=temporary)
                _ = stream.write(payload)
            _ = temporary.replace(path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
