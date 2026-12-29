"""Owner-only journal files. No expansion of existing access or directory repair."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from contextlib import closing, contextmanager
from typing import TYPE_CHECKING

from pydantic import ValidationError

from domain_kernel.discovery.application.errors.replay_unavailable_error import (
    ReplayUnavailableError,
)

if TYPE_CHECKING:
    import sqlite3
    from collections.abc import Generator
    from pathlib import Path


class PrivateDatabase:
    """Provide private local receipt storage."""

    @staticmethod
    def _refusal() -> ReplayUnavailableError:
        """Report only the corrective action."""
        return ReplayUnavailableError(
            message=(
                "Use an owner-only journal and directory without links or extended access grants."
            )
        )

    @staticmethod
    def require_private(*, path: Path, directory: bool = False) -> None:
        """Check effective mode, ownership, file identity and supported ACL semantics."""
        info = path.lstat()
        if (
            sys.platform not in {"darwin", "linux"}
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o077
        ):
            raise PrivateDatabase._refusal()
        if directory:
            if not stat.S_ISDIR(info.st_mode):
                raise PrivateDatabase._refusal()
        elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise PrivateDatabase._refusal()
        # Linux mode group bits bound the effective ACL mask. Darwin ACL grants are separate.
        if sys.platform == "darwin":
            acl = subprocess.run(  # noqa: S603 - Fixed system binary, absolute path and no shell.
                ("/bin/ls", "-lde", str(path.absolute())),
                env={"LC_ALL": "C"},
                capture_output=True,
                check=False,
                timeout=5,
            )
            if acl.returncode or len(acl.stdout.splitlines()) != 1:
                raise PrivateDatabase._refusal()

    @staticmethod
    @contextmanager
    def private_database(
        *, path: Path, create: bool, write: bool = False, journal: bool = True
    ) -> Generator[sqlite3.Connection]:
        """Validate before opening, then bind the SQLite handle to the same owner-only file."""
        import sqlite3  # noqa: PLC0415 - Core imports must remain independent of persistence.

        try:
            if create:
                path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            PrivateDatabase.require_private(path=path.parent, directory=True)
            for suffix in ("-wal", "-shm", "-journal"):
                companion = path.with_name(path.name + suffix)
                if companion.is_symlink() or companion.exists():
                    PrivateDatabase.require_private(path=companion)
            descriptor = os.open(
                path,
                os.O_NOFOLLOW
                | os.O_NONBLOCK
                | (os.O_CREAT | os.O_RDWR if create else os.O_RDWR if write else os.O_RDONLY),
                0o600,
            )
            try:
                PrivateDatabase.require_private(path=path)
                mode = "rw" if create or write else "ro"
                with closing(
                    sqlite3.connect(f"{path.absolute().as_uri()}?mode={mode}", uri=True)
                ) as connection:
                    if not os.path.samestat(os.fstat(descriptor), path.lstat()):
                        raise PrivateDatabase._refusal()
                    _ = connection.execute("PRAGMA trusted_schema=OFF")
                    _ = connection.execute("PRAGMA secure_delete=ON")
                    if create and journal:
                        _ = connection.execute(
                            """CREATE TABLE IF NOT EXISTS responses
                               (key TEXT PRIMARY KEY, digest TEXT, payload BLOB)"""
                        )
                    with connection:
                        yield connection
            finally:
                os.close(descriptor)
        except (OSError, sqlite3.Error, subprocess.SubprocessError, ValidationError):
            raise PrivateDatabase._refusal() from None
