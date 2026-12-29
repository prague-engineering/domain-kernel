"""Hold SQLite file locks outside the caller's process until it seals the inventory.

POSIX releases a process's SQLite locks on any close of the same inode. This
standalone reader never opens SQLite on the source, nor closes a caller's lock.
Only the private copy is opened by SQLite to interpret the committed WAL frames.
"""

from __future__ import annotations

import fcntl
import json
import os
import sqlite3
import stat
import sys
from contextlib import ExitStack, closing
from hashlib import sha256
from pathlib import Path
from shutil import copyfileobj
from typing import BinaryIO, final

_HEADER_SIZE = 100
_INDEX_HEADER_SIZE = 48
_MIN_SECTOR = 512
_MAX_SECTOR = 65536


@final
class SnapshotReader:
    """Hold shared POSIX locks over both rollback and WAL writer lock ranges."""

    def __init__(self, *, source: Path, stack: ExitStack) -> None:
        """Pin each existing regular file without following companions."""
        self.files: dict[Path, BinaryIO] = {}
        self.paths = tuple(
            Path(str(source) + suffix) for suffix in ("", "-shm", "-wal", "-journal")
        )
        for path in self.paths:
            if not os.path.lexists(path):
                continue
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            stream = stack.enter_context(os.fdopen(descriptor, "rb"))
            meta = os.fstat(descriptor)
            if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
                raise ValueError
            fcntl.lockf(descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
            self.files[path] = stream
        self._validate_header()

    def _validate_header(self) -> None:
        db, shm, wal, journal = self.paths
        if db not in self.files:
            raise ValueError
        header = self.files[db].read(_HEADER_SIZE)
        if len(header) != _HEADER_SIZE or header[:16] != b"SQLite format 3\x00":
            raise ValueError
        page = int.from_bytes(header[16:18], "big")
        size = 65536 if page == 1 else page
        if not size or db.stat().st_size % size:
            raise ValueError
        if header[18:20] == b"\x02\x02":
            if shm not in self.files or wal not in self.files or journal in self.files:
                raise ValueError
        elif (
            header[18:20] != b"\x01\x01"
            or shm in self.files
            or wal in self.files
            or int.from_bytes(header[28:32], "big") * size != db.stat().st_size
        ):
            raise ValueError
        elif journal in self.files:
            self._check_cold(journal=journal, header=header, size=size)

    def _check_cold(self, *, journal: Path, header: bytes, size: int) -> None:
        # A writer can die after the first page is journaled but before
        # SQLite marks the journal valid. Admit only that cold shape.
        prefix = self.files[journal].read(28)
        sector = int.from_bytes(prefix[20:24], "big")
        extent = journal.stat().st_size - sector
        if (
            prefix[:12] != bytes(12)
            or prefix[16:20] != header[28:32]
            or int.from_bytes(prefix[24:28], "big") != size
            or not _MIN_SECTOR <= sector <= _MAX_SECTOR
            or sector & (sector - 1)
            or extent < size + 8
            or extent % (size + 8)
        ):
            raise ValueError

    def fingerprint(self) -> str:
        """Compare names, identities and contents, including the WAL index."""
        versions: list[tuple[int, int, int, int, int, str]] = []
        for path in self.paths:
            if path not in self.files:
                if os.path.lexists(path):
                    raise ValueError
                continue
            stream = self.files[path]
            status = os.fstat(stream.fileno())
            if not os.path.samestat(path.lstat(), status) or status.st_nlink != 1:
                raise ValueError
            _ = stream.seek(0)
            digest = sha256()
            while block := stream.read(1024 * 1024):
                digest.update(block)
            versions.append(
                (
                    status.st_dev,
                    status.st_ino,
                    status.st_size,
                    status.st_mtime_ns,
                    status.st_ctime_ns,
                    digest.hexdigest(),
                )
            )
        return json.dumps(versions)

    @staticmethod
    def _index_header(index: BinaryIO, /) -> bytes:
        """Require two complete, identical, initialized WAL-index headers."""
        _ = index.seek(0)
        first = index.read(_INDEX_HEADER_SIZE)
        if (
            len(first) != _INDEX_HEADER_SIZE
            or first != index.read(_INDEX_HEADER_SIZE)
            or first[12] != 1
        ):
            raise ValueError
        return first

    def _check_committed_frames(self, *, source: sqlite3.Connection, clone: Path) -> None:
        locked = self._index_header(self.files[self.paths[1]])
        expected = int.from_bytes(locked[16:20], sys.byteorder)
        if source.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone() != (0, expected, expected):
            raise ValueError
        if not expected:
            return  # An empty WAL has no committed frame to compare.
        # SQLite rebuilt this private index from the WAL alone. Compare page geometry,
        # the commit frame and its checksum, and both generation salts. The local
        # change counter and header checksum can differ after reconstruction.
        # https://www.sqlite.org/walformat.html#the_wal_index_header
        with Path(str(clone) + "-shm").open("rb") as index:
            rebuilt = self._index_header(index)
        if locked[13:40] != rebuilt[13:40]:
            raise ValueError

    def prepare(self, *, image: Path) -> None:
        """Use the SQLite online backup API on the excluded main and WAL pair."""
        clone = image.with_suffix(".source")
        db, _, wal, journal = self.paths
        for path, target in (
            (db, clone),
            (wal, Path(str(clone) + "-wal")),
            (journal, Path(str(clone) + "-journal")),
        ):
            if path in self.files:
                stream = self.files[path]
                _ = stream.seek(0)
                with target.open("xb") as output:
                    copyfileobj(stream, output)
        # SQLite must be able to read a journal pair without recovery. Only
        # a private WAL pair needs writes to reconstruct its shared index.
        mode = "rw" if wal in self.files else "ro"
        with (
            closing(
                sqlite3.connect(database=clone.as_uri() + "?mode=" + mode, uri=True, timeout=0)
            ) as source,
            closing(sqlite3.connect(database=image, timeout=0)) as output,
        ):
            _ = source.execute("PRAGMA trusted_schema=OFF")
            _ = output.execute("PRAGMA trusted_schema=OFF")
            if self.paths[1] in self.files:
                self._check_committed_frames(source=source, clone=clone)
            source.backup(target=output)
            if output.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
                raise ValueError


def _serve() -> None:
    with ExitStack() as stack:
        source = Path(os.fsdecode(bytes.fromhex(input())))
        image = Path(os.fsdecode(bytes.fromhex(input())))
        owner = SnapshotReader(source=source, stack=stack)
        before = owner.fingerprint()
        owner.prepare(image=image)
        if before != owner.fingerprint():
            raise ValueError
        _ = sys.stdout.write("ready\n")
        _ = sys.stdout.flush()
        if input() != "seal" or before != owner.fingerprint():
            sys.exit(5)
        else:
            _ = sys.stdout.write("sealed\n")
            _ = sys.stdout.flush()
            _ = sys.stdin.readline()


if __name__ == "__main__":
    try:
        _serve()
    except BlockingIOError:
        sys.exit(2)
    except (ValueError, sqlite3.DatabaseError):
        sys.exit(3)
    except (EOFError, OSError):
        sys.exit(4)
