"""Private local directories and descriptor-relative, no-replace publication."""

from __future__ import annotations

import ctypes
import errno
import fcntl
import os
import stat
import sys
from contextlib import contextmanager, suppress
from hashlib import file_digest
from pathlib import Path
from shutil import copyfileobj
from typing import TYPE_CHECKING
from uuid import uuid4

from domain_kernel.discovery.infrastructure.replay.private_database import PrivateDatabase
from domain_kernel.maintenance.contracts import Location, MaintenanceError, WorkspaceOrigin
from domain_kernel.shared.domain.validators.path_validation import PathValidation

if TYPE_CHECKING:
    from collections.abc import Generator

IMAGE = "state.sqlite3"
MANIFEST = "manifest.json"
PENDING = ".dk-pending-"
MARKER = ".dk-install"
BACKUP = ".dk-backup"


def canonical(path: Path, /) -> Path:
    """Refuse redirects at any path component."""
    absolute = path.absolute()
    if absolute != absolute.resolve() or ".." in absolute.parts:
        raise MaintenanceError(reason="destination")
    return absolute


def location(path: Path, /, *, absent: bool = False, file: bool = False) -> Location:
    """Capture a stable object identity, or an absent store and its closest ancestor."""
    target = canonical(path)
    existing = target
    if absent:
        while not existing.exists():
            if existing.is_symlink() or existing == existing.parent:
                raise MaintenanceError(reason="source_changed")
            existing = existing.parent
    info = existing.lstat()
    if (
        not info.st_dev
        or not info.st_ino
        or (
            (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1)
            if file
            else not stat.S_ISDIR(info.st_mode)
        )
    ):
        raise MaintenanceError(reason="integrity")
    return Location(
        path=str(target), device=info.st_dev, inode=info.st_ino, absent=existing != target
    )


def selected(*, path: Path, expected: Location) -> None:
    """Recheck a directory, including its volume and inode."""
    if location(path) != expected:
        raise MaintenanceError(reason="destination")


def _exclude_backup(ancestor: Path, /) -> None:
    """Any child would invalidate a sealed inventory. Only proven absence is safe."""
    try:
        _ = (ancestor / BACKUP).lstat()
    except FileNotFoundError:
        return
    raise MaintenanceError(reason="destination")


def separate(
    *,
    destination: Path,
    origin: WorkspaceOrigin,
    backup: Location | None = None,
    existing: bool = False,
) -> Location:
    """Prove disjoint ancestry without opening any original location."""
    absolute = destination.absolute()
    # Even absent companions are SQLite-owned. Creating a directory at one
    # of these names would disable the original on its next ordinary open.
    reserved = {origin.database.path.casefold() + suffix for suffix in ("-wal", "-shm", "-journal")}
    if str(absolute).casefold() in reserved or absolute.name.casefold() in (BACKUP, MARKER):
        raise MaintenanceError(reason="destination")
    protected = (origin.database, *(root for _, root in origin.stores))
    if backup is not None:
        protected = (*protected, backup)
    for root in protected:
        stored = Path(root.path)
        if not stored.is_absolute() or not root.device or not root.inode or ".." in stored.parts:
            raise MaintenanceError(reason="integrity")
        left, right = Path(str(absolute).casefold()), Path(root.path.casefold())
        if left.is_relative_to(right) or right.is_relative_to(left):
            raise MaintenanceError(reason="destination")
    if (
        ".." in absolute.parts
        or any(part.startswith(PENDING) for part in absolute.parts)
        or not absolute.name
    ):
        raise MaintenanceError(reason="destination")
    parent = location(absolute.parent)
    for ancestor in absolute.parents:
        _exclude_backup(ancestor)
        info = ancestor.lstat()
        if any(
            not item.absent and (info.st_dev, info.st_ino) == (item.device, item.inode)
            for item in protected
        ):
            raise MaintenanceError(reason="destination")
    if not existing and os.path.lexists(absolute):
        raise MaintenanceError(reason="destination")
    return parent


@contextmanager
def directory(path: Path, /, *, lock: bool = False) -> Generator[int]:
    """Close the directory handle and its advisory lock together."""
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if lock:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise MaintenanceError(reason="busy") from None
        yield fd
    finally:
        os.close(fd)


def _rename(*, parent: int, source: str, target: str) -> None:
    # Darwin RENAME_EXCL and Linux RENAME_NOREPLACE. Never fall back to rename().
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        move, flags = libc.renameatx_np, 4
    elif sys.platform == "linux" and hasattr(libc, "renameat2"):
        move, flags = libc.renameat2, 1
    else:
        raise MaintenanceError(reason="unsupported")
    if move(parent, os.fsencode(source), parent, os.fsencode(target), flags) != 0:
        code = ctypes.get_errno()
        if code in (errno.EEXIST, errno.ENOTEMPTY):
            raise MaintenanceError(reason="destination")
        if code in (errno.EINVAL, errno.ENOTSUP, errno.ENOSYS):
            raise MaintenanceError(reason="unsupported")
        raise OSError(code, "Exclusive move failed")


def _probe(*, parent: int) -> None:
    """Establish local no-replace and flush support before staging any data."""
    os.fsync(parent)
    first, second = (PENDING + uuid4().hex for _ in range(2))
    os.mkdir(first, mode=0o700, dir_fd=parent)
    try:
        os.mkdir(second, mode=0o700, dir_fd=parent)
        try:
            _rename(parent=parent, source=first, target=second)
        except MaintenanceError as error:
            if error.code != "destination":
                raise
        else:
            raise MaintenanceError(reason="unsupported")
        finally:
            os.rmdir(second, dir_fd=parent)
    finally:
        with suppress(FileNotFoundError):
            os.rmdir(first, dir_fd=parent)
    os.fsync(parent)


def stage(*, parent: Location) -> Path:
    """Mark the stage by name from the instant it exists."""
    path = Path(parent.path)
    name = PENDING + uuid4().hex
    with directory(path, lock=True) as fd:
        selected(path=path, expected=parent)
        _probe(parent=fd)
        os.mkdir(name, mode=0o700, dir_fd=fd)
        os.fsync(fd)
        selected(path=path, expected=parent)
        PrivateDatabase.require_private(path=path / name, directory=True)
    return path / name


def publish(*, source: Location, parent: Location, destination: Path) -> None:
    """Make a fully synced tree visible by one exclusive move under the bound parent."""
    path = destination.parent
    with directory(path, lock=True) as fd:
        selected(path=path, expected=parent)
        status = os.fstat(fd)
        if (status.st_dev, status.st_ino) != (parent.device, parent.inode):
            raise MaintenanceError(reason="destination")
        selected(path=Path(source.path), expected=source)
        _rename(parent=fd, source=Path(source.path).name, target=destination.name)
        os.fsync(fd)
        selected(path=path, expected=parent)
        installed = location(destination)
        if (installed.device, installed.inode) != (source.device, source.inode):
            raise MaintenanceError(reason="destination")


def uniform_tree(*, root: Path, files: set[str], stores: int, flush: bool = False) -> None:
    """Require the exact owner-private tree, including empty named stores."""
    folders = {".", "stores", *(f"stores/{n}" for n in range(stores))}
    for relative in files:
        folders.update(str(p) for p in Path(relative).parents)
    expected = files | folders
    seen: set[str] = set()
    for path in (root, *root.rglob("*")):
        name = path.relative_to(root).as_posix()
        seen.add(name)
        if name not in expected:
            raise MaintenanceError(reason="integrity")
        PrivateDatabase.require_private(path=path, directory=name in folders)
        if flush and name in files:
            with path.open("rb") as stream:
                os.fsync(stream.fileno())
    if seen != expected:
        raise MaintenanceError(reason="integrity")
    if flush:
        for folder in sorted(folders, reverse=True):
            with directory(root / folder) as fd:
                os.fsync(fd)


def digest(path: Path, /) -> str:
    """Read only one non-aliased regular file and detect concurrent changes."""
    if not os.path.lexists(path):
        raise MaintenanceError(reason="integrity")
    before = location(path, file=True)
    with path.open("rb") as stream:
        info = os.fstat(stream.fileno())
        result = "sha256:" + file_digest(stream, "sha256").hexdigest()
    after = path.lstat()
    if (
        before != location(path, file=True)
        or not os.path.samestat(info, after)
        or info.st_ctime_ns != after.st_ctime_ns
    ):
        raise MaintenanceError(reason="source_changed")
    return result


def write(*, path: Path, content: bytes) -> None:
    """Create one private file without replacing a preexisting object."""
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        _ = stream.write(content)


def copy(*, source: Path, target: Path, expected: str) -> None:
    """Stream an already selected file into a fresh private destination."""
    _ = location(source, file=True)
    with (
        source.open("rb") as reader,
        os.fdopen(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as writer,
    ):
        copyfileobj(reader, writer)
    if digest(target) != expected:
        raise MaintenanceError(reason="integrity")


def store_file(*, root: Path, key: str) -> Path:
    """Apply the SDK's own approved relative key rules for every restored file."""
    return root.joinpath(*PathValidation.relative_parts(path=key))
